from __future__ import annotations

import os
from dataclasses import dataclass, replace

from .db import DEFAULT_BASE_URL, Config, Provider, Store
from .operators import ModelError, OpenAIClient, fetch_models
from .session import Session


def mask_key(key: str) -> str:
    """Muestra solo los últimos 4 caracteres de la api_key."""
    if not key:
        return "(sin key)"
    return "****" + key[-4:]


@dataclass
class Connection:
    base_url: str = DEFAULT_BASE_URL
    api_key: str = ""
    model: str = ""
    reasoning_effort: str | None = None
    provider: str | None = None
    timeout: float = 60.0
    source: str = "default"  # "env" | "db" | "default"
    config: Config | None = None  # instantánea para no pisar ajustes de /config

    def client(self) -> OpenAIClient | None:
        if not self.api_key or not self.model:
            return None
        return OpenAIClient(
            self.base_url,
            self.api_key,
            self.model,
            timeout=self.timeout,
            reasoning_effort=self.reasoning_effort,
        )

    def to_config(self) -> Config:
        base = self.config or Config()
        return replace(
            base,
            base_url=self.base_url,
            # Con provider activo la key se guarda solo en providers.
            api_key="" if self.provider else self.api_key,
            model=self.model,
            reasoning_effort=self.reasoning_effort,
            provider=self.provider,
        )

    def sync_from_provider(self, provider: Provider) -> None:
        self.provider = provider.name
        self.base_url = provider.base_url
        self.api_key = provider.api_key
        self.reasoning_effort = provider.reasoning_effort
        self.source = "db"


def connection_from_env(store: Store, session: Session) -> Connection:
    """Precedencia al arrancar: env > sqlite > default."""
    config = store.get_config()
    provider = store.get_provider(config.provider) if config.provider else None
    env_keys = (
        "YOKE_API_KEY",
        "YOKE_MODEL",
        "YOKE_BASE_URL",
        "YOKE_REASONING_EFFORT",
    )
    from_env = any(os.environ.get(k) for k in env_keys)
    conn = Connection(
        base_url=config.base_url,
        # Una sola fuente: provider activo → providers; config directa → config.
        api_key=provider.api_key if provider else config.api_key,
        model=config.model or session.model or "",
        reasoning_effort=config.reasoning_effort,
        provider=config.provider,
        timeout=config.request_timeout,
        source="env" if from_env else "db",
        config=config,
    )
    if os.environ.get("YOKE_BASE_URL"):
        conn.base_url = os.environ["YOKE_BASE_URL"]
    if os.environ.get("YOKE_API_KEY"):
        conn.api_key = os.environ["YOKE_API_KEY"]
    if os.environ.get("YOKE_MODEL"):
        conn.model = os.environ["YOKE_MODEL"]
    effort = (os.environ.get("YOKE_REASONING_EFFORT") or "").strip()
    if effort:
        conn.reasoning_effort = effort
    if os.environ.get("YOKE_TIMEOUT"):
        try:
            conn.timeout = float(os.environ["YOKE_TIMEOUT"])
        except ValueError:
            conn.timeout = config.request_timeout
    session.model = conn.model or None
    return conn


class LiveClient:
    """Proxy mutable: toda selección en caliente cambia el cliente del turno."""

    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    def chat(self, messages: list[dict]) -> str:
        client = self.connection.client()
        if client is None:
            raise ModelError(
                "Operador IA sin configuración: definí api_key y modelo "
                "con /provider y /model."
            )
        return client.chat(messages)


def activate_provider(
    store: Store,
    connection: Connection,
    session: Session,
    provider: Provider,
    models_fn=fetch_models,
) -> str | None:
    """Activa un provider en caliente y persiste. Devuelve aviso si sobra/falta modelo."""
    connection.sync_from_provider(provider)
    model = provider.last_model
    warning = None
    if not model:
        try:
            available = models_fn(provider.base_url, provider.api_key, connection.timeout)
        except ModelError as exc:
            warning = f"No se pudieron listar modelos: {exc}"
            available = []
        if available:
            model = available[0]
        elif not warning:
            warning = "Sin modelos disponibles: elegí uno con /model."
    connection.model = model
    session.model = model or None
    connection.config = store.get_config()
    store.save_config(connection.to_config())
    return warning


def set_model(
    store: Store, connection: Connection, session: Session, model: str
) -> None:
    """Setea el modelo en caliente y recuerda last_model del provider activo."""
    connection.model = model
    session.model = model or None
    connection.config = store.get_config()
    store.save_config(connection.to_config())
    if connection.provider:
        provider = store.get_provider(connection.provider)
        if provider is not None:
            provider.last_model = model
            store.save_provider(provider)


def set_effort(
    store: Store, connection: Connection, effort: str | None
) -> None:
    """Setea reasoning_effort en caliente y persiste en config y provider activo."""
    connection.reasoning_effort = effort
    connection.config = store.get_config()
    store.save_config(connection.to_config())
    if connection.provider:
        provider = store.get_provider(connection.provider)
        if provider is not None:
            provider.reasoning_effort = effort
            store.save_provider(provider)
