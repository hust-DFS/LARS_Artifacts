from collections import defaultdict
from pathlib import Path

from tree_sitter import Parser

from . import constants as cs
from .language_spec import get_language_spec
from .parsers.factory import ProcessorFactory
from .services import IngestorProtocol
from .types_defs import (
    FunctionRegistry,
    LanguageQueries,
    NodeType,
    QualifiedName,
    SimpleNameLookup,
)
from .utils.path_utils import should_skip_path


class FunctionIndex:
    def __init__(self, simple_name_lookup: SimpleNameLookup | None = None) -> None:
        self._entries: FunctionRegistry = {}
        self._simple_name_lookup = simple_name_lookup

    def get(
        self, qualified_name: QualifiedName, default: NodeType | None = None
    ) -> NodeType | None:
        return self._entries.get(qualified_name, default)

    def __contains__(self, qualified_name: QualifiedName) -> bool:
        return qualified_name in self._entries

    def __getitem__(self, qualified_name: QualifiedName) -> NodeType:
        return self._entries[qualified_name]

    def __setitem__(self, qualified_name: QualifiedName, func_type: NodeType) -> None:
        self._entries[qualified_name] = func_type

    def find_ending_with(self, suffix: str) -> list[QualifiedName]:
        if self._simple_name_lookup is not None and suffix in self._simple_name_lookup:
            return sorted(self._simple_name_lookup[suffix])
        return [qn for qn in self._entries.keys() if qn.endswith(f".{suffix}")]


class GraphUpdater:
    def __init__(
        self,
        ingestor: IngestorProtocol,
        repo_path: Path,
        parsers: dict[cs.SupportedLanguage, Parser],
        queries: dict[cs.SupportedLanguage, LanguageQueries],
        unignore_paths: frozenset[str] | None = None,
        exclude_paths: frozenset[str] | None = None,
    ):
        self.ingestor = ingestor
        self.repo_path = repo_path
        self.parsers = parsers
        self.queries = queries
        self.project_name = repo_path.resolve().name
        self.simple_name_lookup: SimpleNameLookup = defaultdict(set)
        self.function_registry = FunctionIndex(
            simple_name_lookup=self.simple_name_lookup
        )
        self.source_files: dict[Path, cs.SupportedLanguage] = {}
        self.unignore_paths = unignore_paths
        self.exclude_paths = exclude_paths

        self.factory = ProcessorFactory(
            ingestor=self.ingestor,
            repo_path=self.repo_path,
            project_name=self.project_name,
            queries=self.queries,
            function_registry=self.function_registry,
            simple_name_lookup=self.simple_name_lookup,
            unignore_paths=self.unignore_paths,
            exclude_paths=self.exclude_paths,
        )

    def run(self) -> None:
        self.ingestor.ensure_node_batch(
            cs.NODE_PROJECT, {cs.KEY_NAME: self.project_name}
        )

        self.factory.structure_processor.identify_structure()

        self._process_files()

        self._process_function_calls()

    def _process_files(self) -> None:
        for filepath in sorted(self.repo_path.rglob("*")):
            if filepath.is_file() and not should_skip_path(
                filepath,
                self.repo_path,
                exclude_paths=self.exclude_paths,
                unignore_paths=self.unignore_paths,
            ):
                lang_config = get_language_spec(filepath.suffix)
                if (
                    lang_config
                    and isinstance(lang_config.language, cs.SupportedLanguage)
                    and lang_config.language in self.parsers
                ):
                    result = self.factory.definition_processor.process_file(
                        filepath,
                        lang_config.language,
                        self.queries,
                        self.factory.structure_processor.structural_elements,
                    )
                    if result:
                        self.source_files[filepath] = lang_config.language

                self.factory.structure_processor.process_generic_file(
                    filepath, filepath.name
                )

    def _process_function_calls(self) -> None:
        # Resolve calls after indexing all definitions, including forward references.
        for file_path, language in self.source_files.items():
            root_node = self.parsers[language].parse(file_path.read_bytes()).root_node
            self.factory.call_processor.process_calls_in_file(
                file_path, root_node, language, self.queries
            )
