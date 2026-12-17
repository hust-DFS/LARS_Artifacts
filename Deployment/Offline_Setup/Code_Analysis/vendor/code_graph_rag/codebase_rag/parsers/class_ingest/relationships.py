from __future__ import annotations

from typing import TYPE_CHECKING

from tree_sitter import Node

from ... import constants as cs
from ...types_defs import NodeType
from . import parent_extraction as pe

if TYPE_CHECKING:
    from ...services import IngestorProtocol
    from ...types_defs import FunctionRegistryProtocol


def create_class_relationships(
    class_node: Node,
    class_qn: str,
    module_qn: str,
    node_type: NodeType,
    ingestor: IngestorProtocol,
    function_registry: FunctionRegistryProtocol,
) -> None:
    parent_classes = pe.extract_cpp_parent_classes(class_node, module_qn)

    ingestor.ensure_relationship_batch(
        (cs.NodeLabel.MODULE, cs.KEY_QUALIFIED_NAME, module_qn),
        cs.RelationshipType.DEFINES,
        (node_type, cs.KEY_QUALIFIED_NAME, class_qn),
    )

    for parent_class_qn in parent_classes:
        create_inheritance_relationship(
            node_type, class_qn, parent_class_qn, function_registry, ingestor
        )


def get_node_type_for_inheritance(
    qualified_name: str,
    function_registry: FunctionRegistryProtocol,
) -> str:
    node_type = function_registry.get(qualified_name, NodeType.CLASS)
    return str(node_type)


def create_inheritance_relationship(
    child_node_type: str,
    child_qn: str,
    parent_qn: str,
    function_registry: FunctionRegistryProtocol,
    ingestor: IngestorProtocol,
) -> None:
    parent_type = get_node_type_for_inheritance(parent_qn, function_registry)
    ingestor.ensure_relationship_batch(
        (child_node_type, cs.KEY_QUALIFIED_NAME, child_qn),
        cs.RelationshipType.INHERITS,
        (parent_type, cs.KEY_QUALIFIED_NAME, parent_qn),
    )
