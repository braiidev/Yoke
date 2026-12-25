from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .connection import (
    Connection,
    activate_provider,
    mask_key,
    set_effort,
    set_model,
)
from .db import BOOTSTRAP_TOOL_NAMES, CONFIG_EXTRA_DEFAULTS, Config, Provider, Store
from .gate import TerminalGate
from .models import Risk, ToolManifest
from .palettes import PALETTE_NAMES
from .operators import ModelError, fetch_models
from .registry import Registry
from .session import Session, default_session_dir

EFFORTS = ("none", "low", "medium", "high")
RISKS = tuple(risk.value for risk in Risk)

HELP = """\
Comandos (sin argumentos; cada uno abre su submenú):
  /help       lista de comandos
  /tools      catálogo de herramientas (CRUD en sqlite)
  /discover   búsqueda léxica de herramientas
  /mode       política de aprobación (manual / automatic)
  /provider   gestionar proveedores y conexión
  /model      modelo del provider activo
  /session    estado y navegación de sesiones
  /history    turnos de la sesión actual
  /new        crear sesión nueva
  /config     ajustes conductuales y paletas (sin credenciales)
  /effort     esfuerzo de razonamiento (none = apagado)
  /memory     idea, sin datos todavía
  /quit /exit salir guardando la sesión

Aprobación: manual pide siempre; automatic preaprueba risk READ/WRITE y pide
EXEC/NET (bash = exec, gobernado por risk en sqlite, sin excepción por nombre).
"""


class MenuIO:
    """Vista 2.5v: texto plano. v3 puede reemplazar esta clase sin tocar lógica."""

    def out(self, text: str = "") -> None:
        print(text)

    def ask(self, prompt: str = "  > ") -> str:
        return input(prompt).strip()


class ScriptedIO(MenuIO):
    """IO guionada para tests: captura salida y devuelve respuestas prefijadas."""

    def __init__(self, answers: list[str] | None = None) -> None:
        self.answers = list(answers or [])
        self.output: list[str] = []

    def out(self, text: str = "") -> None:
        self.output.append(text)

    def ask(self, prompt: str = "  > ") -> str:
        if not self.answers:
            raise EOFError
        return self.answers.pop(0).strip()

    def text(self) -> str:
        return "\n".join(self.output)


@dataclass
class ShellState:
    store: Store
    registry: Registry
    session: Session
    session_path: Path
    connection: Connection
    gate: TerminalGate
    io: MenuIO = field(default_factory=MenuIO)
    models_fn: object = fetch_models  # inyectable en tests; por defecto GET /models
    models_cache: tuple[float, list[str]] | None = None


def _line(state: ShellState, text: str = "") -> None:
    state.io.out(text)


def _ask(state: ShellState, prompt: str, default: str = "") -> str:
    answer = state.io.ask(prompt)
    return default if answer == "" else answer


def _menu(
    state: ShellState,
    title: str,
    options: list[tuple[str, str]],
    lines: list[str] | None = None,
    current: str | None = None,
) -> str | None:
    """Muestra estado + opciones y devuelve la clave elegida (None = volver/EOF)."""
    while True:
        _line(state)
        _line(state, f"  -- {title} --")
        for text in lines or []:
            _line(state, text)
        _line(state)
        for index, (key, label) in enumerate(options, 1):
            mark = "*" if key == current else " "
            _line(state, f"  {mark} [ {index} ] {label}")
        _line(state, "  [ volver ]")
        raw = state.io.ask("  > ").lower()
        if raw in {"", "volver", "v", "q", "salir", "0"}:
            return None
        if raw.isdigit():
            index = int(raw) - 1
            if 0 <= index < len(options):
                return options[index][0]
        else:
            for key, label in options:
                if raw in {key, label.lower()}:
                    return key
        _line(state, "  Opción no reconocida.")


def _choose_effort(state: ShellState, current: str | None) -> str | None:
    """Pide esfuerzo; Enter mantiene, '-' limpia (None)."""
    shown = current or "none"
    raw = _ask(state, f"  effort [{shown}] (none/low/medium/high, '-' apaga): ")
    if raw == "-":
        return None
    if raw == "":
        return current
    if raw.lower() == "none":
        return None
    if raw.lower() in EFFORTS[1:]:
        return raw.lower()
    _line(state, "  Effort inválido; se mantiene el actual.")
    return current


def _sessions_list(state: ShellState) -> list[tuple[Path, dict]]:
    directory = default_session_dir()
    if not directory.exists():
        return []
    # Sin dedup: se listan todas, incluida la actual (marcada con *).
    files = sorted(
        directory.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True
    )
    result: list[tuple[Path, dict]] = []
    for path in files:
        try:
            import json

            data = json.loads(path.read_text(encoding="utf-8"))
            result.append((path, data))
        except (OSError, ValueError):
            continue
    # Si la sesión actual aún no se guardó en disco, se lista igual desde memoria.
    if not any(path.resolve() == state.session_path.resolve() for path, _ in result):
        result.insert(0, (state.session_path, state.session.to_dict()))
    return result


def _pick(state: ShellState, label: str, items: list[str]) -> str | None:
    raw = _ask(state, label)
    if not raw:
        return None
    if raw.isdigit():
        index = int(raw) - 1
        if 0 <= index < len(items):
            return items[index]
        _line(state, "  Número fuera de rango.")
        return None
    return raw if raw in items else None


def _names(items) -> list[str]:
    return [item.name for item in items]


def _pick_provider(state: ShellState, label: str, providers: list[Provider]) -> Provider | None:
    name = _pick(state, label, _names(providers))
    if not name:
        return None
    provider = state.store.get_provider(name)
    if provider is None:
        _line(state, "  Provider inexistente.")
        return None
    return provider


def _replace_session(target: Session, source: Session) -> None:
    target.__dict__.clear()
    target.__dict__.update(source.__dict__)


def _provider_lines(state: ShellState, providers: list[Provider]) -> list[str]:
    conn = state.connection
    lines = [
        f"  actual: {'* ' + conn.provider if conn.provider else '(config directa)'}",
        f"  base_url: {conn.base_url}",
        f"  api_key: {mask_key(conn.api_key)}  effort: {conn.reasoning_effort or 'none'}",
        f"  modelo: {conn.model or '(sin modelo)'}",
    ]
    if providers:
        lines.append("  providers guardados:")
        for provider in providers:
            mark = "*" if provider.name == conn.provider else " "
            lines.append(
                f"    {mark} {provider.name}  {provider.base_url}  "
                f"{mask_key(provider.api_key)}"
            )
    else:
        lines.append("  (sin providers guardados)")
    return lines


def _activate(state: ShellState, provider: Provider) -> None:
    warning = activate_provider(
        state.store,
        state.connection,
        state.session,
        provider,
        models_fn=state.models_fn,
    )
    _line(state, f"  [OK] provider activo: * {provider.name}")
    _line(state, f"  modelo: {state.connection.model or '(sin modelo)'}")
    if warning:
        _line(state, f"  aviso: {warning}")


def menu_help(state: ShellState) -> None:
    _menu(state, "/help", [], [HELP.strip()])


def _tool_lines(tools: list[ToolManifest], selected: str | None) -> list[str]:
    lines = [
        f"  actual: {'* ' + selected if selected else '(ninguna)'}",
        f"  {len(tools)} herramientas en sqlite (predeterminadas: inmutables)",
    ]
    for index, manifest in enumerate(tools, 1):
        mark = "*" if manifest.name == selected else " "
        lines.append(
            f"  {mark} [{index}] {manifest.name} [{manifest.risk.value}]: "
            f"{manifest.description}"
        )
    if selected:
        current = next((m for m in tools if m.name == selected), None)
        if current is not None:
            lines.append(f"  detalle: {current.name}")
            lines.append(f"  risk: {current.risk.value}")
            lines.append(f"  tags: {', '.join(current.tags) if current.tags else '(sin tags)'}")
            params = json.dumps(current.parameters, ensure_ascii=False)
            lines.append(f"  parameters: {params}")
    lines.append(
        "  Aviso: una fila nueva solo registra el catálogo; sin handler en "
        "yoke/tools.py su ejecución dará error."
    )
    return lines


def _ask_nonempty(state: ShellState, prompt: str) -> str | None:
    value = _ask(state, prompt)
    return value or None


def _confirm(state: ShellState, title: str, lines: list[str]) -> bool:
    return _menu(state, title, [("confirmar", "confirmar")], lines) == "confirmar"
def _parse_json_field(
    raw: str, fallback, expected: type
) -> tuple[object | None, str | None]:
    if not raw.strip():
        return fallback, None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"JSON inválido: {exc}"
    if not isinstance(value, expected):
        kind = "objeto" if expected is dict else "lista"
        return None, f"Se esperaba un {kind} JSON."
    return value, None


def _add_tool(state: ShellState, tools: list[ToolManifest]) -> str | None:
    name = _ask_nonempty(state, "  nombre (vacío para cancelar): ")
    if not name:
        return None
    if any(manifest.name == name for manifest in tools):
        _line(state, "  Esa herramienta ya existe.")
        return None
    description = _ask_nonempty(state, "  descripción (vacío para cancelar): ")
    if not description:
        return None
    risk = _ask(state, "  risk [read] (read/write/exec/net): ").lower() or "read"
    if risk not in RISKS:
        _line(state, "  Risk inválido.")
        return None
    params, error = _parse_json_field(
        _ask(state, "  parameters JSON (Enter = {}): "), {}, dict
    )
    if error:
        _line(state, f"  {error}")
        return None
    tags, error = _parse_json_field(
        _ask(state, "  tags JSON (Enter = []): "), [], list
    )
    if error:
        _line(state, f"  {error}")
        return None
    if not all(isinstance(tag, str) for tag in tags):
        _line(state, "  tags debe ser una lista de strings.")
        return None
    try:
        state.store.save_tool(
            ToolManifest(
                name=name,
                description=description,
                risk=Risk(risk),
                parameters=params,
                tags=tuple(tags),
            )
        )
    except ValueError as exc:
        _line(state, f"  {exc}")
        return None
    _line(state, f"  [OK] herramienta agregada: {name}")
    _line(state, "  Sin handler en yoke/tools.py: si el Selector la elige dará error.")
    return name


def _edit_tool(state: ShellState, tools: list[ToolManifest]) -> None:
    name = _pick(state, "  nombre o número a editar (vacío para volver): ", _names(tools))
    if not name:
        return
    if name in BOOTSTRAP_TOOL_NAMES:
        _line(state, "  Las herramientas predeterminadas no se modifican.")
        return
    current = state.store.get_tool(name)
    if current is None:
        _line(state, "  Herramienta inexistente.")
        return
    description = _ask(state, "  descripción (Enter mantiene): ") or current.description
    raw_risk = _ask(state, f"  risk [{current.risk.value}] (Enter mantiene): ").lower()
    if raw_risk and raw_risk not in RISKS:
        _line(state, "  Risk inválido; se mantiene el actual.")
        return
    risk = Risk(raw_risk) if raw_risk else current.risk
    params, error = _parse_json_field(
        _ask(state, "  parameters JSON (Enter mantiene): "), current.parameters, dict
    )
    if error:
        _line(state, f"  {error}")
        return
    tags, error = _parse_json_field(
        _ask(state, "  tags JSON (Enter mantiene, '[]' vacía): "),
        list(current.tags),
        list,
    )
    if error:
        _line(state, f"  {error}")
        return
    if not all(isinstance(tag, str) for tag in tags):
        _line(state, "  tags debe ser una lista de strings.")
        return
    state.store.save_tool(
        ToolManifest(
            name=name,
            description=description,
            risk=risk,
            parameters=params,
            tags=tuple(tags),
        )
    )
    _line(state, f"  [OK] herramienta actualizada: {name}")


def _delete_tool(state: ShellState, tools: list[ToolManifest]) -> str | None:
    name = _pick(state, "  nombre o número a eliminar (vacío para volver): ", _names(tools))
    if not name:
        return None
    if name in BOOTSTRAP_TOOL_NAMES:
        _line(state, "  Las herramientas predeterminadas no se eliminan.")
        return None
    if not _confirm(
        state,
        "/tools · eliminar",
        [f"  se eliminará {name} del catálogo (execution_log no se borra)"],
    ):
        return None
    if state.store.delete_tool(name):
        _line(state, f"  [OK] herramienta eliminada: {name}")
        return name
    _line(state, "  Herramienta inexistente.")
    return None


def menu_tools(state: ShellState) -> None:
    selected: str | None = None
    while True:
        tools = state.registry.active()
        choice = _menu(
            state,
            "/tools",
            [
                ("seleccionar", "seleccionar"),
                ("agregar", "agregar"),
                ("editar", "editar"),
                ("eliminar", "eliminar"),
            ],
            _tool_lines(tools, selected),
            current=selected,
        )
        if choice is None:
            return
        if choice == "seleccionar":
            picked = _pick(
                state,
                "  nombre o número a seleccionar (vacío para volver): ",
                [manifest.name for manifest in tools],
            )
            if picked:
                selected = picked
        elif choice == "agregar":
            added = _add_tool(state, tools)
            if added:
                selected = added
        elif choice == "editar":
            _edit_tool(state, tools)
        elif choice == "eliminar":
            removed = _delete_tool(state, tools)
            if removed and removed == selected:
                selected = None


def menu_discover(state: ShellState) -> None:
    while True:
        query = _ask(state, "\n  texto a buscar (vacío para volver): ")
        if not query:
            return
        results = state.registry.discover(query)
        state.session.log("discovery", query=query, found=bool(results))
        if not results:
            _line(state, "  Herramienta inexistente.")
        else:
            for manifest in results:
                tags = ", ".join(manifest.tags) if manifest.tags else "(sin tags)"
                _line(
                    state,
                    f"  - {manifest.name}: {manifest.description} "
                    f"[risk: {manifest.risk.value}] tags: {tags}",
                )
        choice = _menu(state, "/discover", [("buscar", "buscar")])
        if choice != "buscar":
            return


def menu_mode(state: ShellState) -> None:
    while True:
        choice = _menu(
            state,
            "/mode",
            [("manual", "manual"), ("automatic", "automatic")],
            [f"  actual: {state.session.mode}"],
            current=state.session.mode,
        )
        if choice is None:
            return
        state.session.mode = choice
        state.session.log("mode_change", mode=choice)
        _line(state, f"  [OK] modo: {choice}")


def menu_provider(state: ShellState) -> None:
    while True:
        providers = state.store.providers()
        choice = _menu(
            state,
            "/provider",
            [
                ("seleccionar", "seleccionar"),
                ("agregar", "agregar"),
                ("editar", "editar"),
                ("eliminar", "eliminar"),
            ],
            _provider_lines(state, providers),
        )
        if choice is None:
            return
        if choice == "seleccionar":
            provider = _pick_provider(state, "  nombre o número del provider (vacío para volver): ", providers)
            if provider:
                _activate(state, provider)
        elif choice == "agregar":
            _add_provider(state, providers)
        elif choice == "editar":
            _edit_provider(state, providers)
        elif choice == "eliminar":
            _delete_provider(state, providers)


def _add_provider(state: ShellState, providers: list[Provider]) -> None:
    name = _ask_nonempty(state, "  nombre (vacío para cancelar): ")
    if not name:
        return
    if any(p.name == name for p in providers):
        _line(state, "  Ese provider ya existe.")
        return
    base_url = _ask_nonempty(state, "  base_url (vacío para cancelar): ")
    if not base_url:
        return
    api_key = _ask(state, "  api_key (Enter = vacía): ")
    effort = _choose_effort(state, None)
    provider = Provider(name=name, base_url=base_url, api_key=api_key, reasoning_effort=effort)
    state.store.save_provider(provider)
    _line(state, f"  [OK] provider agregado: {name}")
    if not state.connection.provider:
        _activate(state, provider)


def _edit_provider(state: ShellState, providers: list[Provider]) -> None:
    provider = _pick_provider(state, "  nombre o número a editar (vacío para volver): ", providers)
    if provider is None:
        return
    _line(state, f"  base_url actual: {provider.base_url}")
    provider.base_url = _ask(state, "  base_url (Enter mantiene): ", provider.base_url)
    _line(state, f"  api_key actual: {mask_key(provider.api_key)}")
    raw_key = _ask(
        state, "  api_key (Enter mantiene, '-' limpia): "
    )
    if raw_key == "-":
        provider.api_key = ""
    elif raw_key != "":
        provider.api_key = raw_key
    provider.reasoning_effort = _choose_effort(state, provider.reasoning_effort)
    state.store.save_provider(provider)
    if state.connection.provider == provider.name:
        state.connection.sync_from_provider(provider)
        state.connection.config = state.store.get_config()
        state.store.save_config(state.connection.to_config())
    _line(state, f"  [OK] provider actualizado: {provider.name}")


def _delete_provider(state: ShellState, providers: list[Provider]) -> None:
    provider = _pick_provider(state, "  nombre o número a eliminar (vacío para volver): ", providers)
    if provider is None:
        return
    if provider.name == state.connection.provider:
        _line(state, "  No se puede eliminar el provider activo; seleccioná otro primero.")
        return
    if state.store.delete_provider(provider.name):
        _line(state, f"  [OK] provider eliminado: {provider.name}")
    else:
        _line(state, "  Provider inexistente.")


def menu_model(state: ShellState) -> None:
    conn = state.connection
    # Cache por visita al submenú (o por TTL si models_cache_ttl > 0): una sola
    # consulta a /models aunque el panel se repinte al navegar.
    models: list[str] | None = None
    models_error: str | None = None
    while True:
        ttl = max(0, int(state.store.get_config().models_cache_ttl))
        if ttl > 0 and models is None and state.models_cache is not None:
            cached_at, cached_models = state.models_cache
            if time.time() - cached_at < ttl:
                models = list(cached_models)
        lines = [
            f"  provider: {conn.provider or '(config directa)'}  {conn.base_url}",
            f"  current: * {conn.model or '(sin modelo)'}",
        ]
        if models is None:
            try:
                models = list(state.models_fn(conn.base_url, conn.api_key, conn.timeout))
                if ttl > 0:
                    state.models_cache = (time.time(), list(models))
            except ModelError as exc:
                models_error = str(exc)
                models = []
        if models_error:
            lines.append(f"  No se pudieron listar modelos: {models_error}")
        if models:
            for index, model_id in enumerate(models, 1):
                mark = "*" if model_id == conn.model else " "
                lines.append(f"  {mark} [{index}] {model_id}")
            options = [("seleccionar", "seleccionar")]
        else:
            options = [("ingresar", "ingresar manualmente")]
        choice = _menu(state, "/model", options, lines)
        if choice is None:
            return
        if choice == "seleccionar":
            selected = _pick(
                state, "  número o id del modelo (vacío para volver): ", models
            )
            if selected:
                set_model(state.store, conn, state.session, selected)
                _line(state, f"  [OK] modelo: {selected}")
                return
        elif choice == "ingresar":
            selected = _ask_nonempty(state, "  id del modelo (vacío para cancelar): ")
            if selected:
                set_model(state.store, conn, state.session, selected)
                _line(state, f"  [OK] modelo: {selected}")
                return


def menu_session(state: ShellState) -> None:
    while True:
        sessions = _sessions_list(state)
        lines = [
            f"  actual: {state.session.id}",
            f"  ruta: {state.session_path}",
            f"  cwd: {state.session.cwd}",
            f"  modo: {state.session.mode}  provider: {state.connection.provider or '(directa)'}",
            f"  modelo: {state.connection.model or '(sin modelo)'}",
            f"  turnos: {len(state.session.turnos)}  eventos: {len(state.session.events)}",
        ]
        if sessions:
            lines.append("  sesiones:")
            for index, (path, data) in enumerate(sessions, 1):
                mark = "*" if path.resolve() == state.session_path.resolve() else " "
                lines.append(
                    f"  {mark} [{index}] {data.get('id', path.stem)}  "
                    f"turnos: {len(data.get('turnos', []))}  "
                    f"cwd: {data.get('cwd', '?')}"
                )
        else:
            lines.append("  (sin sesiones)")
        options = []
        if sessions:
            options = [("abrir", "abrir"), ("eliminar", "eliminar")]
        choice = _menu(state, "/session", options, lines)
        if choice is None:
            return
        ids = [data.get("id", path.stem) for path, data in sessions]
        selected = _pick(
            state, "  número o id de la sesión (vacío para volver): ", ids
        )
        if not selected:
            continue
        index = ids.index(selected)
        path = sessions[index][0]
        is_current = path.resolve() == state.session_path.resolve()
        if choice == "abrir":
            if is_current:
                _line(state, "  Ya es la sesión actual.")
                continue
            from .session import Session

            state.session.save(state.session_path)
            loaded = Session.load(path)
            _replace_session(state.session, loaded)
            state.session_path = path
            state.session.model = state.connection.model or None
            _line(state, f"  [OK] sesión abierta: {state.session.id}  cwd: {state.session.cwd}")
        elif choice == "eliminar":
            if is_current:
                _line(state, "  No se puede eliminar la sesión activa; abrí otra primero.")
                continue
            path.unlink()
            _line(state, f"  [OK] sesión eliminada: {selected}")


def menu_history(state: ShellState) -> None:
    lines: list[str] = []
    turnos = state.session.turnos
    if not turnos:
        lines.append("  Sin turnos en esta sesión.")
    else:
        stamps = {
            event.turn: event.ts
            for event in state.session.events
            if event.type == "user_message"
        }
        lines.append(
            f"  {len(turnos)} turnos · más reciente arriba ([1] = último turno)"
        )
        for order, turno in enumerate(reversed(turnos), 1):
            number = len(turnos) - order + 1
            ts = stamps.get(number)
            when = f"{datetime.fromtimestamp(ts).strftime('%H:%M:%S')} " if ts else ""
            lines.append(f"  [{order}] {when}{turno.peticion[:120]}")
            if turno.degradacion:
                lines.append(f"      [DEGRADADO] {turno.degradacion}")
            if not turno.acciones:
                lines.append("      (sin acciones)")
            for accion in turno.acciones:
                detail = (accion.resultado or accion.error or "").splitlines()
                summary = detail[0][:120] if detail else ""
                lines.append(
                    f"      - {accion.tool} {accion.arguments} => {accion.estado}"
                    + (f" :: {summary}" if summary else "")
                )
            if turno.resultado:
                lines.append(f"      respuesta: {turno.resultado[:160]}")
    choice = _menu(
        state, "/history", [("limpiar historial", "limpiar historial")], lines
    )
    if choice != "limpiar historial":
        return
    if not _confirm(
        state,
        "/history · limpiar historial",
        ["  se borrará el historial de prompt guardado (↑↓ en el prompt principal)"],
    ):
        return
    try:
        state.store.clear_prompt_history()
    except (OSError, sqlite3.Error) as exc:
        _line(state, f"  [WARN] No se pudo limpiar historial: {exc}")
        return
    memory_history = getattr(state.io, "history", None)
    if isinstance(memory_history, list):
        memory_history.clear()
    _line(state, "  [OK] historial de prompt limpiado")


def menu_new(state: ShellState) -> None:
    if not _confirm(
        state,
        "/new",
        [f"  se guardará la sesión actual ({state.session.id}) y se creará una nueva"],
    ):
        return
    state.session.save(state.session_path)
    fresh = Session.new(
        state.session.cwd, state.session.mode, state.connection.model or None
    )
    _replace_session(state.session, fresh)
    state.session_path = default_session_dir() / f"{fresh.id}.json"
    state.session.save(state.session_path)
    _line(state, f"  [OK] sesión nueva: {fresh.id}  cwd: {fresh.cwd}")


# Ajustes conductuales de /config: (clave, cuando aplica).
CONFIG_SETTINGS: tuple[tuple[str, str], ...] = (
    ("theme", "en caliente"),
    ("show_commands_in_z1", "en caliente"),
    ("prompt_history_limit", "en caliente"),
    ("restore_last_session", "próximo arranque"),
    ("default_cwd", "próximo arranque"),
    ("default_mode", "sesión nueva"),
    ("always_scope", "en caliente"),
    ("history_filter_secrets", "en caliente"),
    ("request_timeout", "en caliente"),
    ("models_cache_ttl", "en caliente"),
    ("transcript_max_lines", "en caliente"),
    ("suggestions_limit", "en caliente"),
    ("show_icons", "en caliente"),
)
def _config_display(name: str, value: object) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    if name == "default_cwd":
        return str(value or "(cwd actual)")
    if name == "prompt_history_limit" and value == 0:
        return "0 (desactivado)"
    if name == "transcript_max_lines" and value == 0:
        return "0 (sin límite)"
    if name == "models_cache_ttl" and value == 0:
        return "0 (por visita)"
    return str(value)


def _parse_config_value(name: str, raw: str) -> tuple[object | None, str | None]:
    value = raw.strip()
    if name == "theme":
        if value not in PALETTE_NAMES:
            return None, f"Tema inválido; elegí uno de: {', '.join(PALETTE_NAMES)}."
        return value, None
    if name == "default_mode":
        if value not in ("manual", "automatic"):
            return None, "Modo inválido: manual o automatic."
        return value, None
    if name == "always_scope":
        if value not in ("session", "persistent"):
            return None, "Alcance inválido: session o persistent."
        return value, None
    if name == "default_cwd":
        if not value:
            return "", None
        path = Path(value).expanduser()
        if not path.is_dir():
            return None, "default_cwd debe ser un directorio existente."
        return str(path.resolve()), None
    if name in (
        "show_commands_in_z1", "show_icons", "restore_last_session", "history_filter_secrets"
    ):
        if value.lower() in ("on", "true", "si", "sí", "1", "yes"):
            return True, None
        if value.lower() in ("off", "false", "no", "0"):
            return False, None
        return None, "Valor inválido: on u off."
    numeric = {
        "prompt_history_limit": (int, 0, 5000),
        "models_cache_ttl": (int, 0, 3600),
        "transcript_max_lines": (int, 0, 10000),
        "suggestions_limit": (int, 3, 8),
        "request_timeout": (float, 1, 600),
    }[name]
    kind, minimum, maximum = numeric
    try:
        parsed = kind(value)
    except ValueError:
        return None, f"Se esperaba un número {'decimal' if kind is float else 'entero'}."
    if not minimum <= parsed <= maximum:
        return None, f"Fuera de rango: {minimum}–{maximum}."
    return parsed, None


def _apply_config(state: ShellState, config: Config) -> None:
    """Aplica en caliente los ajustes que no requieren reiniciar."""
    state.connection.config = config
    state.connection.timeout = config.request_timeout
    setter = getattr(state.io, "set_config", None)
    if callable(setter):
        setter(config)


def menu_config(state: ShellState) -> None:
    # Puro Yoke: sin credenciales ni conexión (eso vive en /provider, /model, /effort).
    selected: str | None = None
    while True:
        config = state.store.get_config()
        lines = [
            "  Ajustes conductuales y paletas (sin credenciales; conexión en /provider, /model, /effort).",
            "  En caliente: theme, show_commands_in_z1, historial, always_scope, timeout, caché y límites TUI.",
            "  Próximo arranque: restore_last_session, default_cwd · sesión nueva: default_mode.",
            "",
        ]
        for index, (name, when) in enumerate(CONFIG_SETTINGS, 1):
            mark = "*" if name == selected else " "
            lines.append(
                f"  {mark} [{index}] {name}: {_config_display(name, getattr(config, name))} ({when})"
            )
        choice = _menu(state, "/config", [("editar", "editar")], lines)
        if choice is None:
            return
        if choice != "editar":
            continue
        names = [name for name, _ in CONFIG_SETTINGS]
        target = _pick(state, "  nombre o número a editar (vacío para volver): ", names)
        if not target:
            continue
        selected = target
        current = getattr(config, target)
        raw = _ask(
            state,
            f"  {target} [{_config_display(target, current)}] "
            "(Enter mantiene, '-' restaura default): ",
        )
        if raw == "":
            continue
        default = CONFIG_EXTRA_DEFAULTS[target][1]
        value, error = (
            (default, None) if raw == "-" else _parse_config_value(target, raw)
        )
        if error:
            _line(state, f"  [WARN] {error}")
            continue
        setattr(config, target, value)
        try:
            state.store.save_config(config)
        except sqlite3.Error as exc:
            _line(state, f"  [WARN] No se pudo guardar config: {exc}")
            continue
        _apply_config(state, config)
        when = dict(CONFIG_SETTINGS)[target]
        _line(state, f"  [OK] {target}: {_config_display(target, value)} ({when})")


def menu_effort(state: ShellState) -> None:
    while True:
        current = state.connection.reasoning_effort or "none"
        choice = _menu(
            state,
            "/effort",
            [(effort, effort) for effort in EFFORTS],
            [f"  actual: {current} (none = apagado)"],
            current=current,
        )
        if choice is None:
            return
        value = None if choice == "none" else choice
        set_effort(state.store, state.connection, value)
        _line(state, f"  [OK] effort: {value or 'none'}")


def menu_memory(state: ShellState) -> None:
    _menu(
        state,
        "/memory",
        [],
        ["  Idea, sin datos todavía: Yoke no aprende nada de vos por ahora."],
    )


MENUS = {
    "help": menu_help,
    "tools": menu_tools,
    "discover": menu_discover,
    "mode": menu_mode,
    "provider": menu_provider,
    "model": menu_model,
    "session": menu_session,
    "history": menu_history,
    "new": menu_new,
    "config": menu_config,
    "effort": menu_effort,
    "memory": menu_memory,
}


def dispatch(state: ShellState, name: str, rest: str = "") -> str:
    if name in {"quit", "exit"}:
        return "quit"
    handler = MENUS.get(name)
    if handler is None:
        _line(state, f"Comando desconocido: /{name}. Usá /help.")
        return "ok"
    if rest:
        _line(state, "  Los comandos usan submenú; sin argumentos.")
    try:
        handler(state)
    except EOFError:
        pass
    return "ok"
