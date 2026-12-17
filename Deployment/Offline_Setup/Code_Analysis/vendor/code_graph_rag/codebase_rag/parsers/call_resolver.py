from __future__ import annotations

import re

from .. import constants as cs
from ..types_defs import FunctionRegistryProtocol, NodeType
from .import_processor import ImportProcessor


class CallResolver:
    def __init__(
        self,
        function_registry: FunctionRegistryProtocol,
        import_processor: ImportProcessor,
    ) -> None:
        self.function_registry = function_registry
        self.import_processor = import_processor

    def resolve_function_call(
        self,
        call_name: str,
        module_qn: str,
    ) -> tuple[str, str] | None:
        if result := self._try_resolve_via_imports(call_name, module_qn):
            return result

        if result := self._try_resolve_same_module(call_name, module_qn):
            return result

        return self._try_resolve_by_suffix(call_name, module_qn)

    def _try_resolve_via_imports(
        self,
        call_name: str,
        module_qn: str,
    ) -> tuple[str, str] | None:
        if module_qn not in self.import_processor.import_mapping:
            return None

        import_map = self.import_processor.import_mapping[module_qn]

        if result := self._try_resolve_direct_import(call_name, import_map):
            return result

        return self._try_resolve_qualified_call(call_name, import_map, module_qn)

    def _try_resolve_direct_import(
        self, call_name: str, import_map: dict[str, str]
    ) -> tuple[str, str] | None:
        if call_name not in import_map:
            return None
        imported_qn = import_map[call_name]
        if imported_qn in self.function_registry:
            return self.function_registry[imported_qn], imported_qn
        return None

    def _try_resolve_qualified_call(
        self,
        call_name: str,
        import_map: dict[str, str],
        module_qn: str,
    ) -> tuple[str, str] | None:
        if not self._has_separator(call_name):
            return None

        separator = self._get_separator(call_name)
        parts = call_name.split(separator)

        if len(parts) == 2:
            if result := self._resolve_two_part_call(
                parts, separator, import_map, module_qn
            ):
                return result

        return self._resolve_multi_part_call(parts, import_map)

    def _has_separator(self, call_name: str) -> bool:
        return (
            cs.SEPARATOR_DOT in call_name
            or cs.SEPARATOR_DOUBLE_COLON in call_name
            or cs.SEPARATOR_COLON in call_name
        )

    def _get_separator(self, call_name: str) -> str:
        if cs.SEPARATOR_DOUBLE_COLON in call_name:
            return cs.SEPARATOR_DOUBLE_COLON
        if cs.SEPARATOR_COLON in call_name:
            return cs.SEPARATOR_COLON
        return cs.SEPARATOR_DOT

    def _try_resolve_same_module(
        self, call_name: str, module_qn: str
    ) -> tuple[str, str] | None:
        same_module_func_qn = f"{module_qn}.{call_name}"
        if same_module_func_qn in self.function_registry:
            return self.function_registry[same_module_func_qn], same_module_func_qn
        return None

    def _try_resolve_by_suffix(
        self, call_name: str, module_qn: str
    ) -> tuple[str, str] | None:
        search_name = re.split(r"[.:]|::", call_name)[-1]
        possible_matches = self.function_registry.find_ending_with(search_name)
        if not possible_matches:
            return None

        possible_matches.sort(
            key=lambda qn: (self._calculate_import_distance(qn, module_qn), qn)
        )
        best_candidate_qn = possible_matches[0]
        if len(possible_matches) > 1 and (
            self._calculate_import_distance(best_candidate_qn, module_qn)
            == self._calculate_import_distance(possible_matches[1], module_qn)
        ):
            return None
        return self.function_registry[best_candidate_qn], best_candidate_qn

    def _resolve_two_part_call(
        self,
        parts: list[str],
        separator: str,
        import_map: dict[str, str],
        module_qn: str,
    ) -> tuple[str, str] | None:
        object_name, method_name = parts

        if result := self._try_resolve_via_import(
            object_name, method_name, separator, import_map
        ):
            return result

        return self._try_resolve_module_method(method_name, module_qn)

    def _try_resolve_via_import(
        self,
        object_name: str,
        method_name: str,
        separator: str,
        import_map: dict[str, str],
    ) -> tuple[str, str] | None:
        if object_name not in import_map:
            return None

        class_qn = self._resolve_imported_class_qn(
            import_map[object_name], object_name, method_name, separator
        )

        registry_separator = (
            separator if separator == cs.SEPARATOR_COLON else cs.SEPARATOR_DOT
        )
        method_qn = f"{class_qn}{registry_separator}{method_name}"

        if method_qn in self.function_registry:
            return self.function_registry[method_qn], method_qn
        return None

    def _resolve_imported_class_qn(
        self,
        class_qn: str,
        object_name: str,
        method_name: str,
        separator: str,
    ) -> str:
        if cs.SEPARATOR_DOUBLE_COLON in class_qn:
            class_qn = self._resolve_scoped_class_qn(class_qn)

        potential_class_qn = f"{class_qn}.{object_name}"
        test_method_qn = f"{potential_class_qn}{separator}{method_name}"
        if test_method_qn in self.function_registry:
            return potential_class_qn
        return class_qn

    def _resolve_scoped_class_qn(self, class_qn: str) -> str:
        scope_parts = class_qn.split(cs.SEPARATOR_DOUBLE_COLON)
        class_name = scope_parts[-1]

        matching_qns = self.function_registry.find_ending_with(class_name)
        return next(
            (
                qn
                for qn in matching_qns
                if self.function_registry.get(qn) == NodeType.CLASS
            ),
            class_qn,
        )

    def _try_resolve_module_method(
        self, method_name: str, module_qn: str
    ) -> tuple[str, str] | None:
        method_qn = f"{module_qn}.{method_name}"
        if method_qn in self.function_registry:
            return self.function_registry[method_qn], method_qn
        return None

    def _resolve_multi_part_call(
        self,
        parts: list[str],
        import_map: dict[str, str],
    ) -> tuple[str, str] | None:
        class_name = parts[0]
        method_name = cs.SEPARATOR_DOT.join(parts[1:])

        if class_name in import_map:
            class_qn = import_map[class_name]
            method_qn = f"{class_qn}.{method_name}"
            if method_qn in self.function_registry:
                return self.function_registry[method_qn], method_qn

        return None

    def _calculate_import_distance(
        self, candidate_qn: str, caller_module_qn: str
    ) -> int:
        caller_parts = caller_module_qn.split(cs.SEPARATOR_DOT)
        candidate_parts = candidate_qn.split(cs.SEPARATOR_DOT)

        common_prefix = 0
        for i in range(min(len(caller_parts), len(candidate_parts))):
            if caller_parts[i] == candidate_parts[i]:
                common_prefix += 1
            else:
                break

        base_distance = max(len(caller_parts), len(candidate_parts)) - common_prefix

        if candidate_qn.startswith(
            cs.SEPARATOR_DOT.join(caller_parts[:-1]) + cs.SEPARATOR_DOT
        ):
            base_distance -= 1

        return base_distance
