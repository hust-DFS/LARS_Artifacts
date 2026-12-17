from .. import constants as cs
from ..types_defs import FunctionRegistryProtocol


class StdlibExtractor:
    def __init__(
        self,
        function_registry: FunctionRegistryProtocol | None = None,
    ) -> None:
        self.function_registry = function_registry

    def extract_module_path(
        self,
        full_qualified_name: str,
    ) -> str:
        if self.function_registry and full_qualified_name in self.function_registry:
            entity_type = self.function_registry[full_qualified_name]
            if entity_type in (cs.ENTITY_CLASS, cs.ENTITY_FUNCTION, cs.ENTITY_METHOD):
                parts = full_qualified_name.rsplit(cs.SEPARATOR_DOT, 1)
                if len(parts) == 2:
                    return parts[0]

        return self._extract_cpp_stdlib_path(full_qualified_name)

    def _extract_cpp_stdlib_path(self, full_qualified_name: str) -> str:
        parts = full_qualified_name.split(cs.SEPARATOR_DOUBLE_COLON)
        if len(parts) >= 2:
            namespace = parts[0]
            if namespace == cs.CPP_STD_NAMESPACE:
                entity_name = parts[-1]
                if (
                    entity_name[:1].isupper()
                    or entity_name.startswith(cs.CPP_PREFIX_IS)
                    or entity_name.startswith(cs.CPP_PREFIX_HAS)
                    or entity_name in cs.CPP_STDLIB_ENTITIES
                ):
                    return cs.SEPARATOR_DOUBLE_COLON.join(parts[:-1])

        return full_qualified_name
