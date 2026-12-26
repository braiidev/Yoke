from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from .models import Risk, ToolManifest

DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"

# Heurística conservadora para no persistir secretos en el historial del prompt:
# ante duda, se descarta la línea (nunca se guarda un token por error).
_SECRET_RE = re.compile(
    r"(?i)(?:\b(?:api[_-]?key|apikey|secret|token|password|contrase[nñ]a|bearer|authorization)\b"
    r"|\bsk-[A-Za-z0-9_-]{12,}\b"
    r"|\bghp_[A-Za-z0-9]{20,}\b"
    r"|\bAKIA[0-9A-Z]{16}\b)"
)


def looks_like_secret(text: str) -> bool:
    """True si la línea del prompt parece contener una credencial."""
    return bool(_SECRET_RE.search(text))


# Ajustes conductuales de /config: (DDL de migración, default Python).
CONFIG_EXTRA_DEFAULTS: dict[str, tuple[str, object]] = {
    "theme": ("TEXT NOT NULL DEFAULT 'classic'", "classic"),
    "prompt_history_limit": ("INTEGER NOT NULL DEFAULT 500", 500),
    "restore_last_session": ("INTEGER NOT NULL DEFAULT 1", True),
    "default_cwd": ("TEXT NOT NULL DEFAULT ''", ""),
    "default_mode": ("TEXT NOT NULL DEFAULT 'manual'", "manual"),
    "always_scope": ("TEXT NOT NULL DEFAULT 'session'", "session"),
    "history_filter_secrets": ("INTEGER NOT NULL DEFAULT 1", True),
    "request_timeout": ("REAL NOT NULL DEFAULT 60", 60.0),
    "models_cache_ttl": ("INTEGER NOT NULL DEFAULT 0", 0),
    "transcript_max_lines": ("INTEGER NOT NULL DEFAULT 0", 0),
    "suggestions_limit": ("INTEGER NOT NULL DEFAULT 5", 5),
    "show_commands_in_z1": ("INTEGER NOT NULL DEFAULT 0", False),
    "show_icons": ("INTEGER NOT NULL DEFAULT 1", True),
    "retry_mode": ("TEXT NOT NULL DEFAULT 'auto'", "auto"),
}

# Contenido de arranque del catálogo: editable en sqlite, no código fijo.
BOOTSTRAP_TOOLS: tuple[dict, ...] = (
    {
        "nombre": "read",
        "descripcion": "Lee un archivo de texto, con offset y límite de líneas.",
        "risk": Risk.READ.value,
        "parameters": {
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
        "tags": ["archivo", "texto", "leer"],
    },
    {
        "nombre": "write",
        "descripcion": "Crea o sobrescribe un archivo de texto; crea directorios padres.",
        "risk": Risk.WRITE.value,
        "parameters": {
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
        "tags": ["escribir", "archivo", "crear", "sobrescribir"],
    },
    {
        "nombre": "edit",
        "descripcion": "Reemplaza una única aparición exacta de texto en un archivo.",
        "risk": Risk.WRITE.value,
        "parameters": {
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
        "tags": ["editar", "reemplazar", "parche", "archivo"],
    },
    {
        "nombre": "search",
        "descripcion": "Busca texto en un archivo o directorio, sin abrir red.",
        "risk": Risk.READ.value,
        "parameters": {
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
        "tags": ["buscar", "grep", "texto", "archivo", "directorio"],
    },
    {
        "nombre": "list",
        "descripcion": "Lista archivos y carpetas de un directorio.",
        "risk": Risk.READ.value,
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": (
                        "Directorio a listar; por defecto el cwd."
                    ),
                },
            },
            "required": [],
            "additionalProperties": False,
        },
        "tags": ["listar", "directorio", "archivos", "carpeta", "ls"],
    },
    {
        "nombre": "bash",
        "descripcion": "Ejecuta un comando de shell en el cwd con timeout.",
        "risk": Risk.EXEC.value,
        "parameters": {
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
        "tags": ["ejecutar", "comando", "shell", "terminal"],
    },
)
BOOTSTRAP_TOOL_NAMES = frozenset(tool["nombre"] for tool in BOOTSTRAP_TOOLS)


@dataclass
class Config:
    base_url: str = DEFAULT_BASE_URL
    api_key: str = ""
    model: str = ""
    reasoning_effort: str | None = None
    provider: str | None = None
    theme: str = "classic"
    prompt_history_limit: int = 500
    restore_last_session: bool = True
    default_cwd: str = ""
    default_mode: str = "manual"
    always_scope: str = "session"
    history_filter_secrets: bool = True
    request_timeout: float = 60.0
    models_cache_ttl: int = 0
    transcript_max_lines: int = 0
    suggestions_limit: int = 5
    show_commands_in_z1: bool = False
    show_icons: bool = True
    retry_mode: str = "auto"


@dataclass
class Provider:
    name: str
    base_url: str
    api_key: str = ""
    reasoning_effort: str | None = None
    last_model: str = ""


def default_db_path() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "yoke" / "yoke.db"


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _affine(token: str, word: str) -> bool:
    if token == word:
        return True
    if len(token) < 3 or len(word) < 3:
        return False
    return token.startswith(word) or word.startswith(token)


class Store:
    """Persistencia sqlite separada de la sesión efímera."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._bootstrap_tools()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS config (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    base_url TEXT NOT NULL,
                    api_key TEXT NOT NULL,
                    model TEXT NOT NULL,
                    reasoning_effort TEXT,
                    provider TEXT
                );
                CREATE TABLE IF NOT EXISTS providers (
                    name TEXT PRIMARY KEY,
                    base_url TEXT NOT NULL,
                    api_key TEXT NOT NULL,
                    reasoning_effort TEXT,
                    last_model TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS tools (
                    nombre TEXT PRIMARY KEY,
                    descripcion TEXT NOT NULL,
                    risk TEXT NOT NULL,
                    parameters TEXT NOT NULL,
                    tags TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS execution_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    tool TEXT NOT NULL,
                    arguments TEXT NOT NULL,
                    resultado_o_error TEXT NOT NULL,
                    estado TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS prompt_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS always_allowed (
                    key TEXT PRIMARY KEY,
                    created_at REAL NOT NULL
                );
                """
            )
            config_cols = {
                row[1] for row in conn.execute("PRAGMA table_info(config)")
            }
            if "provider" not in config_cols:
                conn.execute("ALTER TABLE config ADD COLUMN provider TEXT")
            for name, (ddl, _default) in CONFIG_EXTRA_DEFAULTS.items():
                if name not in config_cols:
                    conn.execute(f"ALTER TABLE config ADD COLUMN {name} {ddl}")
            cols = {row[1] for row in conn.execute("PRAGMA table_info(tools)")}
            if "tags" not in cols:
                conn.execute("DROP TABLE IF EXISTS tools")
                conn.execute(
                    """
                    CREATE TABLE tools (
                        nombre TEXT PRIMARY KEY,
                        descripcion TEXT NOT NULL,
                        risk TEXT NOT NULL,
                        parameters TEXT NOT NULL,
                        tags TEXT NOT NULL
                    )
                    """
                )
            # Una sola fuente de verdad: con provider activo la key vive en providers.
            conn.execute(
                "UPDATE config SET api_key = '' "
                "WHERE provider IS NOT NULL "
                "AND EXISTS (SELECT 1 FROM providers "
                "WHERE providers.name = config.provider)"
            )

    def _bootstrap_tools(self) -> None:
        with self._connection() as conn:
            count = conn.execute("SELECT COUNT(*) FROM tools").fetchone()[0]
            if count:
                return
            conn.executemany(
                "INSERT INTO tools (nombre, descripcion, risk, parameters, tags) "
                "VALUES (:nombre, :descripcion, :risk, :parameters, :tags)",
                [
                    {
                        **tool,
                        "parameters": json.dumps(
                            tool["parameters"], ensure_ascii=False
                        ),
                        "tags": json.dumps(tool["tags"], ensure_ascii=False),
                    }
                    for tool in BOOTSTRAP_TOOLS
                ],
            )

    _CONFIG_FIELDS = (
        "base_url",
        "api_key",
        "model",
        "reasoning_effort",
        "provider",
        *CONFIG_EXTRA_DEFAULTS.keys(),
    )

    def get_config(self) -> Config:
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT {', '.join(self._CONFIG_FIELDS)} FROM config WHERE id = 1"
            ).fetchone()
        if row is None:
            return Config()
        values = {name: row[name] for name in self._CONFIG_FIELDS}
        values["reasoning_effort"] = values["reasoning_effort"] or None
        values["provider"] = values["provider"] or None
        for name, (_ddl, default) in CONFIG_EXTRA_DEFAULTS.items():
            if values[name] is None:
                values[name] = default
            elif isinstance(default, bool):
                values[name] = bool(values[name])
        return Config(**values)

    def save_config(self, config: Config) -> None:
        # Con provider activo la key se guarda solo en providers.
        api_key = "" if config.provider else config.api_key
        fields = self._CONFIG_FIELDS
        values = {
            name: (api_key if name == "api_key" else getattr(config, name))
            for name in fields
        }
        updates = ", ".join(f"{name}=excluded.{name}" for name in fields)
        with self._connection() as conn:
            conn.execute(
                f"INSERT INTO config (id, {', '.join(fields)}) "
                f"VALUES (1, {', '.join('?' for _ in fields)}) "
                f"ON CONFLICT(id) DO UPDATE SET {updates}",
                tuple(values[name] for name in fields),
            )

    def providers(self) -> list[Provider]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT name, base_url, api_key, reasoning_effort, last_model "
                "FROM providers ORDER BY rowid"
            ).fetchall()
        return [
            Provider(
                name=row["name"],
                base_url=row["base_url"],
                api_key=row["api_key"],
                reasoning_effort=row["reasoning_effort"] or None,
                last_model=row["last_model"] or "",
            )
            for row in rows
        ]

    def get_provider(self, name: str) -> Provider | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT name, base_url, api_key, reasoning_effort, last_model "
                "FROM providers WHERE name = ?",
                (name,),
            ).fetchone()
        if row is None:
            return None
        return Provider(
            name=row["name"],
            base_url=row["base_url"],
            api_key=row["api_key"],
            reasoning_effort=row["reasoning_effort"] or None,
            last_model=row["last_model"] or "",
        )

    def save_provider(self, provider: Provider) -> None:
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO providers "
                "(name, base_url, api_key, reasoning_effort, last_model) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET "
                "base_url=excluded.base_url, api_key=excluded.api_key, "
                "reasoning_effort=excluded.reasoning_effort, "
                "last_model=excluded.last_model",
                (
                    provider.name,
                    provider.base_url,
                    provider.api_key,
                    provider.reasoning_effort,
                    provider.last_model,
                ),
            )

    def delete_provider(self, name: str) -> bool:
        with self._connection() as conn:
            cursor = conn.execute("DELETE FROM providers WHERE name = ?", (name,))
            return cursor.rowcount > 0

    def _manifest(self, row: sqlite3.Row) -> ToolManifest:
        return ToolManifest(
            name=row["nombre"],
            description=row["descripcion"],
            parameters=json.loads(row["parameters"]),
            risk=Risk(row["risk"]),
            tags=tuple(json.loads(row["tags"])),
        )

    def active_tools(self) -> list[ToolManifest]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT nombre, descripcion, risk, parameters, tags FROM tools "
                "ORDER BY rowid"
            ).fetchall()
        return [self._manifest(row) for row in rows]

    def get_tool(self, name: str) -> ToolManifest | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT nombre, descripcion, risk, parameters, tags FROM tools "
                "WHERE nombre = ?",
                (name,),
            ).fetchone()
        return self._manifest(row) if row is not None else None

    def save_tool(self, manifest: ToolManifest) -> None:
        """Alta/edición del catálogo declarativo; las 6 predeterminadas son inmutables."""
        if manifest.name in BOOTSTRAP_TOOL_NAMES:
            raise ValueError(
                f"Las herramientas predeterminadas no se modifican: {manifest.name}"
            )
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO tools "
                "(nombre, descripcion, risk, parameters, tags) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(nombre) DO UPDATE SET "
                "descripcion=excluded.descripcion, risk=excluded.risk, "
                "parameters=excluded.parameters, tags=excluded.tags",
                (
                    manifest.name,
                    manifest.description,
                    manifest.risk.value,
                    json.dumps(manifest.parameters, ensure_ascii=False),
                    json.dumps(list(manifest.tags), ensure_ascii=False),
                ),
            )

    def delete_tool(self, name: str) -> bool:
        """Baja del catálogo; las 6 predeterminadas son inmutables."""
        if name in BOOTSTRAP_TOOL_NAMES:
            raise ValueError(
                f"Las herramientas predeterminadas no se eliminan: {name}"
            )
        with self._connection() as conn:
            cursor = conn.execute("DELETE FROM tools WHERE nombre = ?", (name,))
            return cursor.rowcount > 0

    def discover(self, query: str) -> list[ToolManifest]:
        tokens = [t for t in _words(query) if t]
        if not tokens:
            return []
        scored: list[tuple[int, ToolManifest]] = []
        for manifest in self.active_tools():
            haystack = " ".join(
                (
                    manifest.name,
                    manifest.description,
                    *manifest.tags,
                    json.dumps(manifest.parameters, ensure_ascii=False),
                )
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

    def log_execution(
        self,
        session_id: str,
        timestamp: float,
        tool: str,
        arguments: dict,
        resultado_o_error: str,
        estado: str,
    ) -> None:
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO execution_log "
                "(session_id, timestamp, tool, arguments, resultado_o_error, estado) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    session_id,
                    timestamp,
                    tool,
                    json.dumps(arguments, ensure_ascii=False),
                    resultado_o_error,
                    estado,
                ),
            )

    # --- historial de prompt (persistente, solo UI) ---

    def load_prompt_history(
        self, limit: int | None = None, *, filter_secrets: bool | None = None
    ) -> list[str]:
        config = self.get_config()
        effective_limit = config.prompt_history_limit if limit is None else limit
        hide_secrets = (
            config.history_filter_secrets if filter_secrets is None else filter_secrets
        )
        if effective_limit <= 0:
            return []
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT text FROM ("
                "  SELECT id, text FROM prompt_history ORDER BY id DESC LIMIT ?"
                ") ORDER BY id ASC",
                (effective_limit,),
            ).fetchall()
        # Defensa en profundidad: no cargar secretos de historiales anteriores.
        return [
            row["text"] for row in rows
            if not hide_secrets or not looks_like_secret(row["text"])
        ]

    def append_prompt_history(
        self,
        text: str,
        *,
        limit: int | None = None,
        filter_secrets: bool | None = None,
    ) -> None:
        config = self.get_config()
        effective_limit = config.prompt_history_limit if limit is None else limit
        hide_secrets = (
            config.history_filter_secrets if filter_secrets is None else filter_secrets
        )
        value = text.strip()
        if effective_limit <= 0 or not value or (hide_secrets and looks_like_secret(value)):
            return
        with self._connection() as conn:
            last = conn.execute(
                "SELECT text FROM prompt_history ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if last and last["text"] == value:
                return
            conn.execute(
                "INSERT INTO prompt_history (text, created_at) VALUES (?, ?)",
                (value, __import__('time').time()),
            )
            conn.execute(
                "DELETE FROM prompt_history WHERE id NOT IN ("
                "  SELECT id FROM prompt_history ORDER BY id DESC LIMIT ?"
                ")",
                (effective_limit,),
            )

    def clear_prompt_history(self) -> None:
        """Borra todo el historial de prompt persistido (acción del usuario)."""
        with self._connection() as conn:
            conn.execute("DELETE FROM prompt_history")

    # --- aprobaciones `[ always ]` persistentes (always_scope=persistent) ---

    def always_allowed(self) -> list[str]:
        with self._connection() as conn:
            return [
                row["key"] for row in conn.execute("SELECT key FROM always_allowed")
            ]

    def remember_always_allowed(self, key: str) -> None:
        with self._connection() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO always_allowed (key, created_at) VALUES (?, ?)",
                (key, time.time()),
            )

    def clear_always_allowed(self) -> None:
        with self._connection() as conn:
            conn.execute("DELETE FROM always_allowed")

    def executions(self, limit: int = 100) -> list[dict]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT session_id, timestamp, tool, arguments, "
                "resultado_o_error, estado FROM execution_log "
                "ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "session_id": row["session_id"],
                "timestamp": row["timestamp"],
                "tool": row["tool"],
                "arguments": json.loads(row["arguments"]),
                "resultado_o_error": row["resultado_o_error"],
                "estado": row["estado"],
            }
            for row in rows
        ]
