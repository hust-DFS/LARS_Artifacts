from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from ..constants import SEPARATOR_DOT

if TYPE_CHECKING:
    from tree_sitter import Node

    from ..language_spec import FQNSpec


def resolve_fqn_from_ast(
    func_node: Node,
    file_path: Path,
    repo_root: Path,
    project_name: str,
    fqn_config: FQNSpec,
) -> str | None:
    try:
        func_name = fqn_config.get_name(func_node)
        if not func_name:
            return None
        parts = [func_name]
        current = func_node.parent
        while current:
            if current.type in fqn_config.scope_node_types:
                if scope_name := fqn_config.get_name(current):
                    parts.append(scope_name)
            current = current.parent

        parts.reverse()

        module_parts = fqn_config.file_to_module_parts(file_path, repo_root)
        full_parts = [project_name] + module_parts + parts
        return SEPARATOR_DOT.join(full_parts)

    except (ValueError, UnicodeError):
        return None
