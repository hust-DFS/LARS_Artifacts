from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from tree_sitter import Node, QueryCursor

from ... import constants as cs
from ...types_defs import PropertyDict
from ..utils import ingest_method
from . import cpp_modules
from . import identity as id_
from . import node_type as nt
from . import relationships as rel

if TYPE_CHECKING:
    from ...services import IngestorProtocol
    from ...types_defs import (
        FunctionRegistryProtocol,
        LanguageQueries,
        SimpleNameLookup,
    )


class ClassIngestMixin:
    ingestor: IngestorProtocol
    repo_path: Path
    project_name: str
    function_registry: FunctionRegistryProtocol
    simple_name_lookup: SimpleNameLookup
    module_qn_to_file_path: dict[str, Path]

    def _ingest_cpp_module_declarations(
        self,
        root_node: Node,
        module_qn: str,
        file_path: Path,
    ) -> None:
        cpp_modules.ingest_cpp_module_declarations(
            root_node,
            module_qn,
            file_path,
            self.repo_path,
            self.project_name,
            self.ingestor,
        )

    def _find_cpp_exported_classes(self, root_node: Node) -> list[Node]:
        return cpp_modules.find_cpp_exported_classes(root_node)

    def _ingest_classes_and_methods(
        self,
        root_node: Node,
        module_qn: str,
        language: cs.SupportedLanguage,
        queries: dict[cs.SupportedLanguage, LanguageQueries],
    ) -> None:
        lang_queries = queries[language]
        if not (query := lang_queries[cs.QUERY_CLASSES]):
            return

        cursor = QueryCursor(query)
        captures = cursor.captures(root_node)
        class_nodes = captures.get(cs.CAPTURE_CLASS, [])
        class_nodes.extend(self._find_cpp_exported_classes(root_node))

        file_path = self.module_qn_to_file_path.get(module_qn)

        for class_node in class_nodes:
            if isinstance(class_node, Node):
                self._process_class_node(
                    class_node,
                    module_qn,
                    language,
                    lang_queries,
                    file_path,
                )

    def _process_class_node(
        self,
        class_node: Node,
        module_qn: str,
        language: cs.SupportedLanguage,
        lang_queries: LanguageQueries,
        file_path: Path | None,
    ) -> None:
        identity = id_.resolve_class_identity(
            class_node,
            module_qn,
            language,
            file_path,
            self.repo_path,
            self.project_name,
        )
        if not identity:
            return

        class_qn, class_name = identity
        node_type = nt.determine_node_type(class_node)

        class_props: PropertyDict = {
            cs.KEY_QUALIFIED_NAME: class_qn,
            cs.KEY_NAME: class_name,
            cs.KEY_START_LINE: class_node.start_point[0] + 1,
            cs.KEY_END_LINE: class_node.end_point[0] + 1,
        }
        self.ingestor.ensure_node_batch(node_type, class_props)
        self.function_registry[class_qn] = node_type
        if class_name:
            self.simple_name_lookup[class_name].add(class_qn)

        rel.create_class_relationships(
            class_node,
            class_qn,
            module_qn,
            node_type,
            self.ingestor,
            self.function_registry,
        )
        self._ingest_class_methods(class_node, class_qn, lang_queries)

    def _ingest_class_methods(
        self,
        class_node: Node,
        class_qn: str,
        lang_queries: LanguageQueries,
    ) -> None:
        body_node = class_node.child_by_field_name("body")
        method_query = lang_queries[cs.QUERY_FUNCTIONS]
        if not body_node or not method_query:
            return

        method_cursor = QueryCursor(method_query)
        method_captures = method_cursor.captures(body_node)
        for method_node in method_captures.get(cs.CAPTURE_FUNCTION, []):
            if not isinstance(method_node, Node):
                continue

            ingest_method(
                method_node,
                class_qn,
                cs.NodeLabel.CLASS,
                self.ingestor,
                self.function_registry,
                self.simple_name_lookup,
            )
