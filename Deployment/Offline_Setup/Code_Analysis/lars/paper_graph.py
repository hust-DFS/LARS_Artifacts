"""Build or query the LARS structural code graph (sections 4.2 and 4.3.2)."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Iterable

from Deployment.Offline_Setup.System_Analysis.lars.lcdr import COMPONENT_TO_LAYER

# The upstream exporter distinguishes container types and member definitions.
_RELATIONS = {
    "CONTAINS": "CONTAINS",
    "CONTAINS_PACKAGE": "CONTAINS",
    "CONTAINS_FOLDER": "CONTAINS",
    "CONTAINS_MODULE": "CONTAINS",
    "CONTAINS_FILE": "CONTAINS",
    "DEFINES": "DEFINES",
    "DEFINES_METHOD": "DEFINES",
    "IMPORTS": "IMPORTS",
    "INCLUDES": "INCLUDES",
    "INHERITS": "INHERITS",
    "CALLS": "CALLS",
}
_FIELDS = ("name", "path", "qualified_name", "start_line", "end_line", "component_id")
_STOP = frozenset("the and or for from with this that are was not has have can which when "
                  "while during after before failure issue code service system data".split())

# No user text or model output is evaluated as Cypher.
_SEARCH = """
MATCH (a)-[r]->(b)
WHERE type(r) IN $relations AND (
      a.component_id IN $components OR b.component_id IN $components OR
      any(t IN $terms WHERE
        toLower(coalesce(a.qualified_name, a.path, a.name, '')) CONTAINS t OR
        toLower(coalesce(b.qualified_name, b.path, b.name, '')) CONTAINS t
      )
)
RETURN coalesce(a.qualified_name, a.path, a.name) AS source,
       type(r) AS edge_type, coalesce(b.qualified_name, b.path, b.name) AS target,
       a.path AS source_path, b.path AS target_path,
       a.start_line AS source_line, b.start_line AS target_line,
       a.component_id AS source_component, b.component_id AS target_component,
       r.line AS edge_line
LIMIT 501
"""


def _terms(query: str) -> list[str]:
    tokens = re.findall(r"[a-z][a-z0-9_]{2,63}|[\u4e00-\u9fff]{2,12}", query.lower())
    return list(dict.fromkeys(t for t in tokens if t not in _STOP))[:32]


def _location(node: dict) -> str:
    return node.get("qualified_name") or node.get("path") or node.get("name") or ""


def _inherit_locations(nodes: dict, edges: list) -> None:
    """Pass file metadata down declaration edges without creating dependencies."""
    children: dict[Any, list] = {}
    for a, kind, b, _line in edges:
        if _RELATIONS[kind] == "DEFINES":
            children.setdefault(a, []).append(b)
    for key in ("path", "component_id"):
        pending = [uid for uid in children if nodes[uid].get(key)]
        while pending:
            a = pending.pop()
            for b in children.get(a, ()):
                if not nodes[b].get(key):
                    nodes[b][key] = nodes[a][key]
                    pending.append(b)


def _snapshot(path: Path) -> tuple[dict, list]:
    with path.open(encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if not isinstance(data, dict) or not all(
        isinstance(data.get(k), list) for k in ("nodes", "relationships")
    ):
        raise ValueError("Expected a code-graph-rag JSON export with nodes and relationships")
    nodes = {}
    for row in data["nodes"]:
        uid, props = row["node_id"], row["properties"]
        if uid in nodes or not _location(props):
            raise ValueError("Duplicate graph node ID or missing symbol reference")
        nodes[uid] = {k: props[k] for k in _FIELDS if k in props}
    edges = []
    for edge in data["relationships"]:
        a, kind, b = edge["from_id"], edge["type"], edge["to_id"]
        if a not in nodes or b not in nodes:
            raise ValueError("Relationship refers to a missing graph node")
        if kind in _RELATIONS:
            edges.append((a, kind, b, (edge.get("properties") or {}).get("line")))
    _inherit_locations(nodes, edges)
    return nodes, edges


def _rows(nodes: dict, edges: list, terms: list[str], components: list[str]) -> Iterable[dict]:
    hits = set()
    selected = set(components)
    for uid, node in nodes.items():
        symbol = _location(node).lower()
        if node.get("component_id") in selected or any(term in symbol for term in terms):
            hits.add(uid)
    for a, kind, b, line in edges:
        if a not in hits and b not in hits:
            continue
        src, dst = nodes[a], nodes[b]
        yield {
            "source": _location(src), "target": _location(dst), "edge_type": kind,
            "source_path": src.get("path"), "target_path": dst.get("path"),
            "source_line": src.get("start_line"), "target_line": dst.get("start_line"),
            "source_component": src.get("component_id"), "target_component": dst.get("component_id"),
            "edge_line": line,
        }


class PaperGraph:
    def __init__(self, backend: str, path: Path | None, host: str, port: int) -> None:
        self.backend = backend
        self.nodes, self.edges = {}, []
        self.reader = None
        self.truncated = False
        if backend == "snapshot":
            if path is None:
                raise ValueError("Supply the graph JSON path for the snapshot backend")
            self.nodes, self.edges = _snapshot(Path(path))
        elif backend == "memgraph":
            from .code_graph_database import MemgraphReader
            self.reader = MemgraphReader(host, port, max_rows=500)
        elif backend != "none":
            raise ValueError("Graph backend must be none, snapshot, local or memgraph")

    def _extend_call_paths(self, results: list[dict]) -> None:
        """Follow one more observed call; never synthesize a missing link."""
        targets = {r["target"] for r in results if r["relation"] == "CALLS"}
        if not targets:
            return
        if self.reader is None:
            following = (
                (_location(self.nodes[a]), _location(self.nodes[b]))
                for a, edge, b, _line in self.edges
                if edge == "CALLS" and _location(self.nodes[a]) in targets
            )
        else:
            edges, truncated = self.reader.fetch_all(
                "MATCH (a)-[:CALLS]->(b) WHERE a.qualified_name IN $targets "
                "RETURN a.qualified_name AS caller, b.qualified_name AS callee LIMIT 501",
                {"targets": sorted(targets)},
            )
            self.truncated |= truncated
            following = ((item["caller"], item["callee"]) for item in edges)
        successors: dict[str, set] = {}
        for caller, callee in following:
            if caller in targets and callee:
                successors.setdefault(caller, set()).add(callee)
        for row in results:
            if row["relation"] == "CALLS":
                path = [row["source"], row["target"]]
                extra = sorted(successors.get(row["target"], set()) - set(path))[:3]
                row["call_paths"] = [path + [name] for name in extra] or [path]

    def search(self, query: str, *, components: list[str], top_k: int = 10) -> list[dict]:
        """Prioritize query matches in requested components; keep traceable edges."""
        unknown = set(components) - COMPONENT_TO_LAYER.keys()
        if unknown:
            raise ValueError(f"Unknown LCDR components: {sorted(unknown)}")
        if top_k < 1 or self.backend == "none":
            return []
        terms = _terms(query)
        if not terms and not components:
            return []
        if self.reader is None:
            rows = _rows(self.nodes, self.edges, terms, components)
        else:
            rows, truncated = self.reader.fetch_all(
                _SEARCH, {"components": components, "terms": terms, "relations": list(_RELATIONS)}
            )
            self.truncated |= truncated

        candidates = {}
        for row in rows:
            a, b, edge = row["source"], row["target"], row["edge_type"]
            if not a or not b or edge not in _RELATIONS:
                continue
            observed = {row.get("source_component"), row.get("target_component")} - {None}
            assigned = sorted(set(components) & observed)
            if components and observed and not assigned:
                continue
            text = f"{a} {b}".lower()
            matches = [t for t in terms if t in text]
            if not matches and not assigned:
                continue
            rank = (bool(assigned), len(matches), edge == "CALLS", sum(map(len, matches)))
            ref = f"code:{a}-[{edge}]->{b}"
            if row.get("edge_line"):
                ref += f"@{row['edge_line']}"
            candidates[ref] = (rank, {
                **row, "relation": _RELATIONS[edge], "evidence_ref": ref,
                "matched_terms": matches, "matched_components": assigned,
            })
        # Cover distinct matching components before filling the remaining slots.
        ranked = sorted(candidates.values(), key=lambda item: item[1]["evidence_ref"])
        ranked.sort(key=lambda item: item[0], reverse=True)
        result, represented = {}, set()
        for _, row in ranked:
            if set(row["matched_components"]) - represented:
                result[row["evidence_ref"]] = row
                represented.update(row["matched_components"])
                if len(result) == top_k:
                    break
        for _, row in ranked:
            if len(result) == top_k:
                break
            result[row["evidence_ref"]] = row
        selected = list(result.values())
        self._extend_call_paths(selected)
        return selected


def load_graph(
    path: Path | None = None, *, backend: str = "none", host: str = "localhost",
    port: int = 7687,
) -> PaperGraph:
    if backend == "local" or (path is not None and backend == "none"):
        backend = "snapshot"
    if backend == "memgraph" and path is not None:
        raise ValueError("Choose one graph source, either a snapshot or Memgraph")
    return PaperGraph(backend, path, host, port)


class _SnapshotWriter:
    """Implement the vendored IngestorProtocol without a database or model."""

    def __init__(self, keys: dict) -> None:
        self.keys = keys
        self.ids: dict[tuple, int] = {}
        self.nodes: list[dict] = []
        self.pending: dict[tuple, dict] = {}

    def ensure_node_batch(self, label, properties):
        key = self.keys[label]
        ref = (label, key, properties[key])
        if ref not in self.ids:
            self.ids[ref] = len(self.nodes)
            self.nodes.append({"node_id": len(self.nodes), "labels": [label], "properties": {}})
        self.nodes[self.ids[ref]]["properties"].update(
            {name: properties[name] for name in _FIELDS if name in properties}
        )

    def ensure_relationship_batch(self, from_spec, rel_type, to_spec, properties=None):
        if rel_type in _RELATIONS:
            self.pending[from_spec, rel_type, to_spec] = (
                {"line": properties["line"]} if properties and "line" in properties else {}
            )

    def export(self) -> dict:
        relationships = [
            {"from_id": self.ids[a], "to_id": self.ids[b], "type": kind, "properties": props}
            for (a, kind, b), props in self.pending.items()
            if a in self.ids and b in self.ids
        ]
        return {
            "nodes": self.nodes,
            "relationships": relationships,
            "metadata": {
                "total_nodes": len(self.nodes), "total_relationships": len(relationships),
                "unresolved_edges": len(self.pending) - len(relationships),
            },
        }


def _includes(writer: _SnapshotWriter, repo: Path, parser: Any) -> None:
    """Resolve quoted includes against the including file's own directory only."""
    files = {key[2] for key in writer.ids if key[:2] == ("File", "path")}
    for relative in sorted(files):
        path = repo / relative
        if path.suffix.lower() not in {".cpp", ".cxx", ".cc", ".hpp", ".h", ".hxx", ".hh", ".c"}:
            continue
        source = path.read_bytes()
        if b"include" not in source:
            continue
        stack = [parser.parse(source).root_node]
        while stack:
            node = stack.pop()
            if node.type == "preproc_include":
                operand = node.child_by_field_name("path")
                if operand is None or operand.type != "string_literal":
                    continue
                name = operand.text[1:-1].decode("utf-8", "replace")
                target = (path.parent / name).resolve()
                if target.is_relative_to(repo) and str(target.relative_to(repo)) in files:
                    writer.ensure_relationship_batch(
                        ("File", "path", relative), "INCLUDES",
                        ("File", "path", str(target.relative_to(repo))),
                        {"line": node.start_point.row + 1},
                    )
            elif node.type == "translation_unit" or node.type.startswith("preproc_"):
                stack.extend(node.named_children)


def build_snapshot(repo: Path, *, component_map: dict[str, str] | None = None) -> dict:
    """Build C++ relations. The longest mapped path prefix selects the Table 1 component."""
    repo = repo.resolve(strict=True)
    if not repo.is_dir():
        raise NotADirectoryError(repo)
    component_map = component_map or {}
    for prefix, component in component_map.items():
        if component not in COMPONENT_TO_LAYER or Path(prefix).is_absolute() or ".." in Path(prefix).parts:
            raise ValueError(f"Invalid repository prefix or component for {prefix!r}")
    if sys.version_info < (3, 12):
        raise RuntimeError("The bundled parser requires Python 3.12 or newer")
    vendor = Path(__file__).resolve().parents[1] / "vendor" / "code_graph_rag"
    if str(vendor) not in sys.path:
        sys.path.insert(0, str(vendor))
    from codebase_rag.config import load_cgrignore_patterns
    from codebase_rag.constants import NODE_UNIQUE_CONSTRAINTS
    from codebase_rag.graph_updater import GraphUpdater
    from codebase_rag.parser_loader import load_parsers

    ignore = load_cgrignore_patterns(repo)
    parsers, queries = load_parsers()
    writer = _SnapshotWriter(NODE_UNIQUE_CONSTRAINTS)
    GraphUpdater(writer, repo, parsers, queries, ignore.unignore, ignore.exclude).run()
    _includes(writer, repo, parsers["cpp"])
    data = writer.export()
    data["metadata"]["parsers"] = sorted(str(lang) for lang in parsers)
    if not any("Module" in node["labels"] for node in data["nodes"]):
        raise ValueError("No C++ modules parsed. Check the source path and .cgrignore.")
    if component_map:
        prefixes = sorted(component_map, key=lambda key: len(Path(key).parts), reverse=True)
        for node in data["nodes"]:
            props = node["properties"]
            if props.get("path"):
                for prefix in prefixes:
                    if Path(props["path"]).is_relative_to(prefix):
                        props["component_id"] = component_map[prefix]
                        break
    _inherit_locations(
        {row["node_id"]: row["properties"] for row in data["nodes"]},
        [(e["from_id"], e["type"], e["to_id"], None) for e in data["relationships"]],
    )
    return data


def _ingest_snapshot(data: dict, ingestor, keys: dict[str, str]) -> None:
    """Load the same parsed relationships and component IDs used by local retrieval."""
    refs = {}
    ingestor.ensure_constraints()
    for node in data["nodes"]:
        label = node["labels"][0]
        key = keys[label]
        props = node["properties"]
        refs[node["node_id"]] = (label, key, props[key])
        ingestor.ensure_node_batch(label, props)
    ingestor.flush_nodes()
    for edge in data["relationships"]:
        ingestor.ensure_relationship_batch(
            refs[edge["from_id"]], edge["type"], refs[edge["to_id"]], edge["properties"]
        )
    ingestor.flush_all()


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the LARS Tree-sitter code graph")
    parser.add_argument("--repo", required=True, type=Path, help="Trusted project checkout")
    parser.add_argument("--output", type=Path, help="New graph JSON file")
    parser.add_argument("--memgraph", action="store_true",
                        help="Load the parsed graph into MEMGRAPH_HOST:MEMGRAPH_PORT without clearing it")
    parser.add_argument("--component-map", type=Path, help="Reviewed JSON map from relative paths to C1–C35")
    args = parser.parse_args()
    if not (args.output or args.memgraph):
        parser.error("Choose --output, --memgraph, or both")
    bindings = json.loads(args.component_map.read_text(encoding="utf-8-sig")) if args.component_map else None
    data = build_snapshot(args.repo, component_map=bindings)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
    if args.memgraph:
        from codebase_rag.constants import NODE_UNIQUE_CONSTRAINTS
        from codebase_rag.services.graph_service import MemgraphIngestor

        host = os.getenv("MEMGRAPH_HOST", "localhost")
        port = int(os.getenv("MEMGRAPH_PORT", "7687"))
        with MemgraphIngestor(host, port) as ingestor:
            _ingest_snapshot(data, ingestor, NODE_UNIQUE_CONSTRAINTS)


if __name__ == "__main__":
    main()
