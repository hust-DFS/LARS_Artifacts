from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .. import constants as cs
from ..types_defs import ASTNode, FunctionRegistryProtocol, SimpleNameLookup
from .class_ingest import ClassIngestMixin
from .function_ingest import FunctionIngestMixin

if TYPE_CHECKING:
    from ..services import IngestorProtocol
    from ..types_defs import LanguageQueries
    from .import_processor import ImportProcessor


class DefinitionProcessor(FunctionIngestMixin, ClassIngestMixin):
    def __init__(
        self,
        ingestor: IngestorProtocol,
        repo_path: Path,
        project_name: str,
        function_registry: FunctionRegistryProtocol,
        simple_name_lookup: SimpleNameLookup,
        import_processor: ImportProcessor,
        module_qn_to_file_path: dict[str, Path],
    ):
        super().__init__()
        self.ingestor = ingestor
        self.repo_path = repo_path
        self.project_name = project_name
        self.function_registry = function_registry
        self.simple_name_lookup = simple_name_lookup
        self.import_processor = import_processor
        self.module_qn_to_file_path = module_qn_to_file_path

    def process_file(
        self,
        file_path: Path,
        language: cs.SupportedLanguage,
        queries: dict[cs.SupportedLanguage, LanguageQueries],
        structural_elements: dict[Path, str | None],
    ) -> tuple[ASTNode, cs.SupportedLanguage] | None:
        if isinstance(file_path, str):
            file_path = Path(file_path)
        relative_path = file_path.relative_to(self.repo_path)
        relative_path_str = str(relative_path)

        source_bytes = file_path.read_bytes()
        lang_queries = queries[language]
        parser = lang_queries.get(cs.KEY_PARSER)
        if not parser:
            return None

        tree = parser.parse(source_bytes)
        root_node = tree.root_node

        module_qn = cs.SEPARATOR_DOT.join(
            [self.project_name] + list(relative_path.with_suffix("").parts)
        )
        self.module_qn_to_file_path[module_qn] = file_path

        self.ingestor.ensure_node_batch(
            cs.NodeLabel.MODULE,
            {
                cs.KEY_QUALIFIED_NAME: module_qn,
                cs.KEY_NAME: file_path.name,
                cs.KEY_PATH: relative_path_str,
            },
        )

        parent_rel_path = relative_path.parent
        parent_container_qn = structural_elements.get(parent_rel_path)
        parent_label, parent_key, parent_val = (
            (cs.NodeLabel.PACKAGE, cs.KEY_QUALIFIED_NAME, parent_container_qn)
            if parent_container_qn
            else (
                (cs.NodeLabel.FOLDER, cs.KEY_PATH, str(parent_rel_path))
                if parent_rel_path != Path(".")
                else (cs.NodeLabel.PROJECT, cs.KEY_NAME, self.project_name)
            )
        )
        self.ingestor.ensure_relationship_batch(
            (parent_label, parent_key, parent_val),
            cs.RelationshipType.CONTAINS_MODULE,
            (cs.NodeLabel.MODULE, cs.KEY_QUALIFIED_NAME, module_qn),
        )

        self.import_processor.parse_imports(root_node, module_qn, language, queries)
        self._ingest_cpp_module_declarations(root_node, module_qn, file_path)
        self._ingest_all_functions(root_node, module_qn, language, queries)
        self._ingest_classes_and_methods(root_node, module_qn, language, queries)

        return (root_node, language)
