from __future__ import annotations

from tree_sitter import Node

from ... import constants as cs
from ...types_defs import NodeType


def determine_node_type(class_node: Node) -> NodeType:
    match class_node.type:
        case cs.TS_ENUM_DECLARATION | cs.TS_ENUM_SPECIFIER | cs.TS_ENUM_CLASS_SPECIFIER:
            return NodeType.ENUM
        case cs.TS_STRUCT_SPECIFIER:
            return NodeType.CLASS
        case cs.TS_UNION_SPECIFIER:
            return NodeType.UNION
        case cs.CppNodeType.TEMPLATE_DECLARATION:
            node_type = extract_template_class_type(class_node) or NodeType.CLASS
            return node_type
        case _:
            return NodeType.CLASS


def extract_template_class_type(template_node: Node) -> NodeType | None:
    for child in template_node.children:
        match child.type:
            case cs.CppNodeType.CLASS_SPECIFIER | cs.TS_STRUCT_SPECIFIER:
                return NodeType.CLASS
            case cs.TS_ENUM_SPECIFIER:
                return NodeType.ENUM
            case cs.TS_UNION_SPECIFIER:
                return NodeType.UNION
    return None
