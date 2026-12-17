from __future__ import annotations

from pathlib import Path

from tree_sitter import Node

from ... import constants as cs
from ...language_spec import LANGUAGE_FQN_SPECS
from ...utils.fqn_resolver import resolve_fqn_from_ast
from ..cpp import utils as cpp_utils
from ..utils import safe_decode_text


def resolve_class_identity(
    class_node: Node,
    module_qn: str,
    language: cs.SupportedLanguage,
    file_path: Path | None,
    repo_path: Path,
    project_name: str,
) -> tuple[str, str] | None:
    if (fqn_config := LANGUAGE_FQN_SPECS.get(language)) and file_path:
        if class_qn := resolve_fqn_from_ast(
            class_node,
            file_path,
            repo_path,
            project_name,
            fqn_config,
        ):
            class_name = class_qn.split(cs.SEPARATOR_DOT)[-1]
            return class_qn, class_name

    if class_node.type == cs.CppNodeType.FUNCTION_DEFINITION:
        class_name = cpp_utils.extract_exported_class_name(class_node)
    else:
        class_name = extract_cpp_class_name(class_node)

    if not class_name:
        return None
    class_qn = cpp_utils.build_qualified_name(class_node, module_qn, class_name)
    return class_qn, class_name


def extract_cpp_class_name(class_node: Node) -> str | None:
    if class_node.type == cs.CppNodeType.TEMPLATE_DECLARATION:
        for child in class_node.children:
            if child.type in cs.CPP_COMPOUND_TYPES:
                return extract_cpp_class_name(child)

    for child in class_node.children:
        if child.type == cs.TS_TYPE_IDENTIFIER and child.text:
            return safe_decode_text(child)

    name_node = class_node.child_by_field_name(cs.KEY_NAME)
    return safe_decode_text(name_node) if name_node and name_node.text else None
