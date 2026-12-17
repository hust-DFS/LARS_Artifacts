"""Read-only access to the LARS code graph. Database bindings are optional for snapshots."""
from __future__ import annotations

from typing import Any, Iterable


class MemgraphReader:
    def __init__(self, host: str, port: int, max_rows: int = 50) -> None:
        self.host = host
        self.port = port
        self.max_rows = max_rows

    def fetch_all(
        self, query: str, params: dict[str, Any] | None = None
    ) -> tuple[list[dict], bool]:
        import mgclient

        connection = mgclient.connect(host=self.host, port=self.port)
        connection.autocommit = True
        cursor = connection.cursor()
        try:
            cursor.execute(query, params or {})
            description = cursor.description or []
            columns = [
                item.name if hasattr(item, "name") else item[0]
                for item in description
            ]
            rows = cursor.fetchmany(self.max_rows + 1)
            truncated = len(rows) > self.max_rows
            return [
                {
                    str(key): _plain_value(value)
                    for key, value in zip(columns, row)
                }
                for row in rows[: self.max_rows]
            ], truncated
        finally:
            cursor.close()
            connection.close()


def _plain_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _plain_value(item) for key, item in value.items()}
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        return [_plain_value(item) for item in value]
    properties = getattr(value, "properties", None)
    if isinstance(properties, dict):
        return {str(key): _plain_value(item) for key, item in properties.items()}
    return str(value)
