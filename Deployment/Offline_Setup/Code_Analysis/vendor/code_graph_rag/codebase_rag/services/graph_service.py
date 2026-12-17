from collections import defaultdict
from collections.abc import Generator, Sequence
from contextlib import contextmanager

import mgclient

from ..constants import (
    ERR_SUBSTR_ALREADY_EXISTS,
    KEY_PROPS,
    NODE_UNIQUE_CONSTRAINTS,
)
from ..cypher_queries import (
    build_constraint_query,
    build_index_query,
    build_merge_node_query,
    build_merge_relationship_query,
    wrap_with_unwind,
)
from ..types_defs import (
    BatchParams,
    CursorProtocol,
    BatchWrapper,
    NodeBatchRow,
    PropertyDict,
    PropertyValue,
    RelBatchRow,
)


class MemgraphIngestor:
    def __init__(self, host: str, port: int, batch_size: int = 1000):
        self._host = host
        self._port = port
        if batch_size < 1:
            raise ValueError("batch_size must be a positive integer")
        self.batch_size = batch_size
        self.conn: mgclient.Connection | None = None
        self.node_buffer: list[tuple[str, dict[str, PropertyValue]]] = []
        self.relationship_buffer: list[
            tuple[
                tuple[str, str, PropertyValue],
                str,
                tuple[str, str, PropertyValue],
                dict[str, PropertyValue] | None,
            ]
        ] = []

    def __enter__(self) -> "MemgraphIngestor":
        self.conn = mgclient.connect(host=self._host, port=self._port)
        self.conn.autocommit = True
        return self

    def __exit__(
        self, exc_type: type | None, exc_val: Exception | None, exc_tb: object
    ) -> None:
        try:
            if exc_type is None:
                self.flush_all()
        finally:
            if self.conn:
                self.conn.close()

    @contextmanager
    def _get_cursor(self) -> Generator[CursorProtocol, None, None]:
        if not self.conn:
            raise ConnectionError("Not connected to Memgraph.")
        cursor: CursorProtocol | None = None
        try:
            cursor = self.conn.cursor()
            yield cursor
        finally:
            if cursor:
                cursor.close()

    def _execute_query(self, query: str) -> None:
        with self._get_cursor() as cursor:
            try:
                cursor.execute(query)
            except Exception as exc:
                if ERR_SUBSTR_ALREADY_EXISTS not in str(exc).lower():
                    raise

    def _execute_batch(self, query: str, params_list: Sequence[BatchParams]) -> None:
        if not params_list:
            return
        with self._get_cursor() as cursor:
            cursor.execute(wrap_with_unwind(query), BatchWrapper(batch=params_list))

    def ensure_constraints(self) -> None:
        for label, prop in NODE_UNIQUE_CONSTRAINTS.items():
            self._execute_query(build_constraint_query(label, prop))
        self._ensure_indexes()

    def _ensure_indexes(self) -> None:
        for label, prop in NODE_UNIQUE_CONSTRAINTS.items():
            self._execute_query(build_index_query(label, prop))

    def ensure_node_batch(
        self, label: str, properties: dict[str, PropertyValue]
    ) -> None:
        self.node_buffer.append((label, properties))
        if len(self.node_buffer) >= self.batch_size:
            self.flush_nodes()

    def ensure_relationship_batch(
        self,
        from_spec: tuple[str, str, PropertyValue],
        rel_type: str,
        to_spec: tuple[str, str, PropertyValue],
        properties: dict[str, PropertyValue] | None = None,
    ) -> None:
        from_label, from_key, from_val = from_spec
        to_label, to_key, to_val = to_spec
        self.relationship_buffer.append(
            (
                (from_label, from_key, from_val),
                rel_type,
                (to_label, to_key, to_val),
                properties,
            )
        )
        if len(self.relationship_buffer) >= self.batch_size:
            self.flush_nodes()
            self.flush_relationships()

    def flush_nodes(self) -> None:
        if not self.node_buffer:
            return

        nodes_by_label: defaultdict[str, list[dict[str, PropertyValue]]] = defaultdict(
            list
        )
        for label, props in self.node_buffer:
            nodes_by_label[label].append(props)
        for label, props_list in nodes_by_label.items():
            if not props_list:
                continue
            id_key = NODE_UNIQUE_CONSTRAINTS.get(label)
            if not id_key:
                raise ValueError(f"Missing unique key for node type {label}")

            batch_rows: list[NodeBatchRow] = []
            for props in props_list:
                row_props: PropertyDict = {
                    k: v for k, v in props.items() if k != id_key
                }
                batch_rows.append(NodeBatchRow(id=props[id_key], props=row_props))

            if not batch_rows:
                continue

            query = build_merge_node_query(label, id_key)
            self._execute_batch(query, batch_rows)
        self.node_buffer.clear()

    def flush_relationships(self) -> None:
        if not self.relationship_buffer:
            return

        rels_by_pattern: defaultdict[
            tuple[str, str, str, str, str], list[RelBatchRow]
        ] = defaultdict(list)
        for from_node, rel_type, to_node, props in self.relationship_buffer:
            pattern = (from_node[0], from_node[1], rel_type, to_node[0], to_node[1])
            rels_by_pattern[pattern].append(
                RelBatchRow(from_val=from_node[2], to_val=to_node[2], props=props or {})
            )

        for pattern, params_list in rels_by_pattern.items():
            from_label, from_key, rel_type, to_label, to_key = pattern
            has_props = any(p[KEY_PROPS] for p in params_list)
            query = build_merge_relationship_query(
                from_label, from_key, rel_type, to_label, to_key, has_props
            )
            self._execute_batch(query, params_list)

        self.relationship_buffer.clear()

    def flush_all(self) -> None:
        self.flush_nodes()
        self.flush_relationships()
