from __future__ import annotations

from pathlib import Path

from tree_sitter import Node, QueryCursor

from .. import constants as cs
from ..services import IngestorProtocol
from ..types_defs import FunctionRegistryProtocol, LanguageQueries
from .call_resolver import CallResolver
from .cpp import utils as cpp_utils
from .import_processor import ImportProcessor
from .class_ingest.identity import resolve_class_identity


class CallProcessor:
    def __init__(
        self,
        ingestor: IngestorProtocol,
        repo_path: Path,
        project_name: str,
        function_registry: FunctionRegistryProtocol,
        import_processor: ImportProcessor,
    ) -> None:
        self.ingestor = ingestor
        self.repo_path = repo_path
        self.project_name = project_name

        self._resolver = CallResolver(
            function_registry=function_registry,
            import_processor=import_processor,
        )

    def process_calls_in_file(
        self,
        file_path: Path,
        root_node: Node,
        language: cs.SupportedLanguage,
        queries: dict[cs.SupportedLanguage, LanguageQueries],
    ) -> None:
        relative_path = file_path.relative_to(self.repo_path)

        module_qn = cs.SEPARATOR_DOT.join(
            [self.project_name] + list(relative_path.with_suffix("").parts)
        )

        query = queries[language][cs.QUERY_CALLS]
        if not query:
            return
        calls = QueryCursor(query).captures(root_node).get(cs.CAPTURE_CALL, [])
        for call in sorted(calls, key=lambda node: node.start_byte):
            target = self._get_call_target_name(call)
            if not target:
                continue
            callee = self._resolver.resolve_function_call(target, module_qn)
            if not callee or callee[0] not in (cs.NodeLabel.FUNCTION, cs.NodeLabel.METHOD):
                continue
            caller = self._caller(call, file_path, module_qn, language)
            if caller:
                self.ingestor.ensure_relationship_batch(
                    (caller[0], cs.KEY_QUALIFIED_NAME, caller[1]),
                    cs.RelationshipType.CALLS,
                    (callee[0], cs.KEY_QUALIFIED_NAME, callee[1]),
                    {"line": call.start_point.row + 1},
                )

    def _caller(self, call: Node, path: Path, module: str, language: cs.SupportedLanguage):
        """Attribute a call only to its innermost enclosing definition."""
        parent = call.parent
        while parent:
            if parent.type == cs.TS_CPP_LAMBDA_EXPRESSION:
                name = f"{cs.PREFIX_LAMBDA}{parent.start_point.row}_{parent.start_point.column}"
                return cs.NodeLabel.FUNCTION, cpp_utils.build_qualified_name(parent, module, name)
            if parent.type == cs.TS_CPP_FUNCTION_DEFINITION:
                name = cpp_utils.extract_function_name(parent)
                if not name:
                    return None
                if cpp_utils.is_out_of_class_method_definition(parent):
                    owner = cpp_utils.extract_class_name_from_out_of_class_method(parent)
                    if not owner:
                        return None
                    return cs.NodeLabel.METHOD, f"{module}.{owner.replace('::', '.')}.{name}"
                scope = parent.parent
                while scope:
                    if scope.type in cs.SPEC_CPP_CLASS_TYPES:
                        cls = resolve_class_identity(scope, module, language, path,
                                                     self.repo_path, self.project_name)
                        return (cs.NodeLabel.METHOD, f"{cls[0]}.{name}") if cls else None
                    scope = scope.parent
                return cs.NodeLabel.FUNCTION, cpp_utils.build_qualified_name(parent, module, name)
            parent = parent.parent
        return cs.NodeLabel.MODULE, module

    def _get_call_target_name(self, call_node: Node) -> str | None:
        if func_child := call_node.child_by_field_name(cs.TS_FIELD_FUNCTION):
            match func_child.type:
                case (
                    cs.TS_IDENTIFIER
                    | cs.CppNodeType.QUALIFIED_IDENTIFIER
                ):
                    if func_child.text is not None:
                        return str(func_child.text.decode(cs.ENCODING_UTF8))
                case cs.TS_CPP_FIELD_EXPRESSION:
                    field_node = func_child.child_by_field_name(cs.FIELD_FIELD)
                    if field_node and field_node.text:
                        return str(field_node.text.decode(cs.ENCODING_UTF8))

        return None
