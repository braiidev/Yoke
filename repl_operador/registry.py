from __future__ import annotations

import re

from .models import Risk, ToolManifest

MANIFESTS: tuple[ToolManifest, ...] = (
    ToolManifest(
        name="read",
        description="Lee un archivo de texto, con offset y límite de líneas.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Ruta del archivo."},
                "offset": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Línea inicial, 1-indexada.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5000,
                    "description": "Máximo de líneas.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        risk=Risk.READ,
        tags=("archivo", "texto", "leer"),
    ),
    ToolManifest(
        name="write",
        description="Crea o sobrescribe un archivo de texto; crea directorios padres.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Ruta del archivo."},
                "content": {
                    "type": "string",
                    "description": "Contenido completo a escribir.",
                },
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
        risk=Risk.WRITE,
        tags=("escribir", "archivo", "crear", "sobrescribir"),
    ),
    ToolManifest(
        name="edit",
        description="Reemplaza una única aparición exacta de texto en un archivo.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Ruta del archivo."},
                "old": {
                    "type": "string",
                    "description": "Texto exacto existente; debe aparecer una vez.",
                },
                "new": {
                    "type": "string",
                    "description": "Texto de reemplazo.",
                },
            },
            "required": ["path", "old", "new"],
            "additionalProperties": False,
        },
        risk=Risk.WRITE,
        tags=("editar", "reemplazar", "parche", "archivo"),
    ),
    ToolManifest(
        name="bash",
        description="Ejecuta un comando de shell en el cwd con timeout.",
        parameters={
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Comando de shell a ejecutar.",
                },
            },
            "required": ["command"],
            "additionalProperties": False,
        },
        risk=Risk.EXEC,
        tags=("ejecutar", "comando", "shell", "terminal"),
    ),
    ToolManifest(
        name="search",
        description="Busca texto en un archivo o directorio, sin abrir red.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Texto a buscar."},
                "path": {
                    "type": "string",
                    "description": (
                        "Archivo o directorio raíz de la búsqueda; por defecto el cwd."
                    ),
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        risk=Risk.READ,
        tags=("buscar", "grep", "texto", "archivo", "directorio"),
    ),
)


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _affine(token: str, word: str) -> bool:
    """Coincide si una palabra empieza igual que la otra (list/listar)."""
    if token == word:
        return True
    if len(token) < 3 or len(word) < 3:
        return False
    return token.startswith(word) or word.startswith(token)


class Registry:
    """Registro declarativo: única fuente de verdad de las herramientas."""

    def active(self) -> list[ToolManifest]:
        return list(MANIFESTS)

    def get(self, name: str) -> ToolManifest | None:
        for manifest in MANIFESTS:
            if manifest.name == name:
                return manifest
        return None

    def discover(self, query: str) -> list[ToolManifest]:
        tokens = [t for t in _words(query) if t]
        if not tokens:
            return []
        scored: list[tuple[int, ToolManifest]] = []
        for manifest in MANIFESTS:
            haystack = " ".join(
                (manifest.name, manifest.description, *manifest.tags)
            ).lower()
            words = _words(haystack)
            score = sum(
                1
                for token in tokens
                if any(_affine(token, word) for word in words)
            )
            if score:
                scored.append((score, manifest))
        scored.sort(key=lambda item: (-item[0], item[1].name))
        return [manifest for _, manifest in scored]
