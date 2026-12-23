from __future__ import annotations

from .db import Store
from .models import ToolManifest


class Registry:
    """Registro declarativo: lee el catálogo editable desde sqlite."""

    def __init__(self, store: Store | None = None) -> None:
        self.store = store or Store()

    def active(self) -> list[ToolManifest]:
        return self.store.active_tools()

    def get(self, name: str) -> ToolManifest | None:
        return self.store.get_tool(name)

    def discover(self, query: str) -> list[ToolManifest]:
        return self.store.discover(query)
