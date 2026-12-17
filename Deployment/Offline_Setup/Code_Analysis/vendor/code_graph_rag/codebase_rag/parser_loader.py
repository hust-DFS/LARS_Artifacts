import tree_sitter_cpp
from tree_sitter import Language, Parser, Query

from . import constants as cs
from .language_spec import LANGUAGE_SPECS, LanguageSpec
from .types_defs import LanguageQueries


def _build_query_pattern(node_types: tuple[str, ...], capture_name: str) -> str:
    return " ".join([f"({node_type}) @{capture_name}" for node_type in node_types])


def _build_combined_import_pattern(lang_config: LanguageSpec) -> str:
    import_patterns = _build_query_pattern(
        lang_config.import_node_types, cs.CAPTURE_IMPORT
    )
    import_from_patterns = _build_query_pattern(
        lang_config.import_from_node_types, cs.CAPTURE_IMPORT_FROM
    )

    all_patterns: list[str] = []
    if import_patterns.strip():
        all_patterns.append(import_patterns)
    if import_from_patterns.strip() and import_from_patterns != import_patterns:
        all_patterns.append(import_from_patterns)
    return " ".join(all_patterns)


def _create_optional_query(language: Language, pattern: str | None) -> Query | None:
    return Query(language, pattern) if pattern else None


def _create_language_queries(
    language: Language,
    parser: Parser,
    lang_config: LanguageSpec,
) -> LanguageQueries:
    function_patterns = lang_config.function_query or _build_query_pattern(
        lang_config.function_node_types, cs.CAPTURE_FUNCTION
    )
    class_patterns = lang_config.class_query or _build_query_pattern(
        lang_config.class_node_types, cs.CAPTURE_CLASS
    )
    call_patterns = lang_config.call_query or _build_query_pattern(
        lang_config.call_node_types, cs.CAPTURE_CALL
    )
    combined_import_patterns = _build_combined_import_pattern(lang_config)

    return LanguageQueries(
        functions=_create_optional_query(language, function_patterns),
        classes=_create_optional_query(language, class_patterns),
        calls=_create_optional_query(language, call_patterns),
        imports=_create_optional_query(language, combined_import_patterns),
        config=lang_config,
        language=language,
        parser=parser,
    )


def load_parsers() -> tuple[
    dict[cs.SupportedLanguage, Parser], dict[cs.SupportedLanguage, LanguageQueries]
]:
    lang = cs.SupportedLanguage.CPP
    language = Language(tree_sitter_cpp.language())
    parser = Parser(language)
    queries = _create_language_queries(language, parser, LANGUAGE_SPECS[lang])
    return {lang: parser}, {lang: queries}
