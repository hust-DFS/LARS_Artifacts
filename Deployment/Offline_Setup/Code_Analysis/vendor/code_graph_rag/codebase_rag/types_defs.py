from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from enum import StrEnum
from typing import TYPE_CHECKING, NamedTuple, Protocol, TypedDict

from .constants import NodeLabel

if TYPE_CHECKING:
    from tree_sitter import Language, Node, Parser, Query

    from .models import LanguageSpec

PropertyValue = str | int | float | bool | list[str] | None
PropertyDict = dict[str, PropertyValue]


class NodeBatchRow(TypedDict):
    id: PropertyValue
    props: PropertyDict


class RelBatchRow(TypedDict):
    from_val: PropertyValue
    to_val: PropertyValue
    props: PropertyDict


BatchParams = NodeBatchRow | RelBatchRow | PropertyDict


class BatchWrapper(TypedDict):
    batch: Sequence[BatchParams]


type SimpleName = str
type QualifiedName = str
type SimpleNameLookup = defaultdict[SimpleName, set[QualifiedName]]

NodeIdentifier = tuple[NodeLabel | str, str, str | None]


type ASTNode = Node


class NodeType(StrEnum):
    FUNCTION = "Function"
    METHOD = "Method"
    CLASS = "Class"
    ENUM = "Enum"
    UNION = "Union"


type FunctionRegistry = dict[QualifiedName, NodeType]


class FunctionRegistryProtocol(Protocol):
    def __contains__(self, qualified_name: QualifiedName) -> bool: ...
    def __getitem__(self, qualified_name: QualifiedName) -> NodeType: ...
    def __setitem__(
        self, qualified_name: QualifiedName, func_type: NodeType
    ) -> None: ...
    def get(
        self, qualified_name: QualifiedName, default: NodeType | None = None
    ) -> NodeType | None: ...
    def find_ending_with(self, suffix: str) -> list[QualifiedName]: ...


class CursorProtocol(Protocol):
    def execute(
        self,
        query: str,
        params: dict[str, PropertyValue]
        | Sequence[BatchParams]
        | BatchWrapper
        | None = None,
    ) -> None: ...
    def close(self) -> None: ...


class TreeSitterNodeProtocol(Protocol):
    @property
    def type(self) -> str: ...
    @property
    def children(self) -> list[TreeSitterNodeProtocol]: ...
    @property
    def text(self) -> bytes: ...


class CgrignorePatterns(NamedTuple):
    exclude: frozenset[str]
    unignore: frozenset[str]


class LanguageQueries(TypedDict):
    functions: Query | None
    classes: Query | None
    calls: Query | None
    imports: Query | None
    config: LanguageSpec
    language: Language
    parser: Parser
