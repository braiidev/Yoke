from __future__ import annotations

import json
import sqlite3
import textwrap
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
from .db import BOOTSTRAP_TOOL_NAMES, Config, Provider, Store
from .gate import TerminalGate
from .inline import INLINE_CONFIG_FIELDS, InlineField, _norm, inline_row
from .models import Risk, ToolManifest
from .operators import ModelError, fetch_models
from .paths import resolve_path
from .registry import Registry
from .session import Session, default_session_dir

EFFORTS = ("none", "low", "medium", "high")
RISKS = tuple(risk.value for risk in Risk)

HELP = """\
Comandos:
  /help       lista de comandos
  /tools      catálogo de herramientas
  /discover   búsqueda de herramientas
  /mode       aprobación: manual o automática
  /provider   proveedores y conexión
  /model      modelo del proveedor activo
  /session    sesiones y nombre
  /cd         cambiar el path de la sesión
  /clear      limpiar la vista (no elimina historial, solo la vista)
  /history    turnos de la sesión actual
  /new        sesión nueva
  /config     ajustes y paletas
  /effort     esfuerzo de razonamiento
  /memory     idea, sin datos todavía
  /quit /exit salir guardando la sesión

Aprobación:
  manual      pide confirmación antes de cada acción
  automática  aprueba lectura y escritura; pide ejecución y red
"""


class MenuIO:
    """Vista 2.5v: texto plano. v3 puede reemplazar esta clase sin tocar lógica."""

    def out(self, text: str = "") -> None:
        print(text)

    def live(self, text: str = "", style: str = "") -> None:
        self.out(text)

    def clear_panel(self) -> None:
        """Sin Z2 en modo plano: no hay vista que limpiar sin borrar Z1."""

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


def _state_row(label: str, value: object, width: int = 0) -> str:
    """Fila de estado con etiqueta alineada a la columna de `:`."""
    return f"  {label:<{max(width, len(label))}}: {value}"


def _detail_lines(label: str, text: str, width: int = 12) -> list[str]:
    """Envuelve un texto largo manteniendo alineada la etiqueta."""
    prefix = _state_row(label, "", width)
    return textwrap.wrap(
        text,
        width=74,
        initial_indent=prefix,
        subsequent_indent=" " * len(prefix),
        break_long_words=False,
        break_on_hyphens=False,
    ) or [prefix.rstrip()]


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
        if raw.startswith("__pair__:"):
            return raw  # gesto de Z2: ver pareja Q&A completa, sin pasar por Z3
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
    raw = _ask(state, f"  esfuerzo [{shown}] (none/low/medium/high, '-' apaga): ")
    if raw == "-":
        return None
    if raw == "":
        return current
    if raw.lower() == "none":
        return None
    if raw.lower() in EFFORTS[1:]:
        return raw.lower()
    _line(state, "  Esfuerzo inválido; se mantiene el actual.")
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
        _state_row("proveedor", "* " + conn.provider if conn.provider else "(config directa)", 9),
        _state_row("dirección", conn.base_url, 9),
        _state_row("clave", mask_key(conn.api_key), 9),
        _state_row("esfuerzo", conn.reasoning_effort or "none", 9),
        _state_row("modelo", conn.model or "(sin modelo)", 9),
    ]
    if providers:
        lines.append("  proveedores:")
        for provider in providers:
            mark = "*" if provider.name == conn.provider else " "
            lines.append(
                f"    {mark} {provider.name}  {provider.base_url}  "
                f"{mask_key(provider.api_key)}"
            )
    else:
        lines.append("  (sin proveedores)")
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
    lines = [f"  cantidad: {len(tools)}"]
    for index, manifest in enumerate(tools, 1):
        mark = "*" if manifest.name == selected else " "
        lines.append(
            f"  {mark} [{index}] {manifest.name} [{manifest.risk.value}]: "
            f"{manifest.description}"
        )
    if selected:
        current = next((m for m in tools if m.name == selected), None)
        if current is not None:
            lines.extend(
                [
                    _state_row("seleccionada", current.name, 12),
                    _state_row("riesgo", current.risk.value, 12),
                    _state_row(
                        "etiquetas",
                        ", ".join(current.tags) if current.tags else "(sin etiquetas)",
                        12,
                    ),
                    *_detail_lines(
                        "parámetros", json.dumps(current.parameters, ensure_ascii=False)
                    ),
                ]
            )
    lines.append(
        "  Aviso: una fila agregada solo registra el catálogo; sin código de "
        "ejecución dará error."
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
    risk = _ask(state, "  riesgo [read] (read/write/exec/net): ").lower() or "read"
    if risk not in RISKS:
        _line(state, "  Riesgo inválido.")
        return None
    params, error = _parse_json_field(
        _ask(state, "  parámetros JSON (Enter = {}): "), {}, dict
    )
    if error:
        _line(state, f"  {error}")
        return None
    tags, error = _parse_json_field(
        _ask(state, "  etiquetas JSON (Enter = []): "), [], list
    )
    if error:
        _line(state, f"  {error}")
        return None
    if not all(isinstance(tag, str) for tag in tags):
        _line(state, "  Las etiquetas deben ser una lista de textos.")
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
    _line(state, "  Sin código de ejecución: si el Selector la elige dará error.")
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
    raw_risk = _ask(state, f"  riesgo [{current.risk.value}] (Enter mantiene): ").lower()
    if raw_risk and raw_risk not in RISKS:
        _line(state, "  Riesgo inválido; se mantiene el actual.")
        return
    risk = Risk(raw_risk) if raw_risk else current.risk
    params, error = _parse_json_field(
        _ask(state, "  parámetros JSON (Enter mantiene): "), current.parameters, dict
    )
    if error:
        _line(state, f"  {error}")
        return
    tags, error = _parse_json_field(
        _ask(state, "  etiquetas JSON (Enter mantiene, '[]' vacía): "),
        list(current.tags),
        list,
    )
    if error:
        _line(state, f"  {error}")
        return
    if not all(isinstance(tag, str) for tag in tags):
        _line(state, "  Las etiquetas deben ser una lista de textos.")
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
    base_url = _ask_nonempty(state, "  dirección (vacío para cancelar): ")
    if not base_url:
        return
    api_key = _ask(state, "  clave (Enter = vacía): ")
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
    _line(state, _state_row("dirección actual", provider.base_url, 17))
    provider.base_url = _ask(state, "  dirección (Enter mantiene): ", provider.base_url)
    _line(state, _state_row("clave actual", mask_key(provider.api_key), 17))
    raw_key = _ask(
        state, "  clave (Enter mantiene, '-' limpia): "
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
            _state_row("actual", state.session.id, 12),
            _state_row("nombre", state.session.nombre or "(sin nombre)", 12),
            _state_row("ruta", state.session_path, 12),
            _state_row("path", state.session.cwd, 12),
            _state_row("modo", state.session.mode, 12),
            _state_row("proveedor", state.connection.provider or "(directa)", 12),
            _state_row("modelo", state.connection.model or "(sin modelo)", 12),
            _state_row("turnos", len(state.session.turnos), 12),
            _state_row("eventos", len(state.session.events), 12),
        ]
        if sessions:
            lines.append("  sesiones:")
            for index, (path, data) in enumerate(sessions, 1):
                mark = "*" if path.resolve() == state.session_path.resolve() else " "
                name = data.get("nombre", "")
                label = f"{data.get('id', path.stem)} · {name}" if name else data.get("id", path.stem)
                lines.append(
                    f"  {mark} [{index}] {label}  "
                    f"turnos: {len(data.get('turnos', []))}  "
                    f"path: {data.get('cwd', '?')}"
                )
        else:
            lines.append("  (sin sesiones)")
        options = []
        if sessions:
            options = [
                ("abrir", "abrir"),
                ("renombrar", "renombrar"),
                ("eliminar", "eliminar"),
            ]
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
            _line(state, f"  [OK] sesión abierta: {state.session.id}  path: {state.session.cwd}")
        elif choice == "renombrar":
            name = _ask(state, "  nombre (vacío = quitar nombre): ")
            if is_current:
                state.session.nombre = name
                state.session.save(state.session_path)
            else:
                data = sessions[index][1]
                data["nombre"] = name
                path.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            _line(state, f"  [OK] nombre actualizado: {selected}" + (f" · {name}" if name else ""))
        elif choice == "eliminar":
            if is_current:
                _line(state, "  No se puede eliminar la sesión activa; abrí otra primero.")
                continue
            path.unlink()
            _line(state, f"  [OK] sesión eliminada: {selected}")


def _show_pair(state: ShellState, order: int) -> None:
    """Muestra la pareja pedido/respuesta completa, sin truncar ni tocar Z1."""
    turnos = state.session.turnos
    if not 1 <= order <= len(turnos):
        return
    turno = turnos[len(turnos) - order]
    lines = [
        _state_row("turno", f"[{order}] de {len(turnos)}", 12),
        *_detail_lines("pedido", turno.peticion),
    ]
    if turno.degradacion:
        lines.extend(_detail_lines("degradado", turno.degradacion))
    if not turno.acciones:
        lines.append(_state_row("acciones", "(sin acciones)", 12))
    for accion in turno.acciones:
        lines.extend(
            _detail_lines("acción", f"{accion.tool} {accion.arguments} => {accion.estado}")
        )
        detail = accion.resultado or accion.error or ""
        if detail:
            lines.extend(_detail_lines("detalle", detail))
    lines.extend(_detail_lines("respuesta", turno.resultado or "(sin respuesta)"))
    _menu(state, f"/history · pareja {order}", [], lines)


def menu_history(state: ShellState) -> None:
    turnos = state.session.turnos
    while True:
        lines: list[str] = []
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
        options = [("limpiar historial", "limpiar historial")]
        if turnos:
            options.insert(0, ("ver pareja", "ver pareja"))
        choice = _menu(state, "/history", options, lines)
        if choice is None:
            return
        if isinstance(choice, str) and choice.startswith("__pair__:"):
            try:
                _show_pair(state, int(choice.split(":", 1)[1]))
            except ValueError:
                pass
            continue  # vuelve al listado completo, sin filtrar
        if choice == "ver pareja" and turnos:
            selected = _pick(
                state,
                "  número de la pareja (vacío para volver): ",
                [str(i) for i in range(1, len(turnos) + 1)],
            )
            if selected:
                _show_pair(state, int(selected))
            continue
        if choice != "limpiar historial":
            return
        break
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


def _apply_cd(state: ShellState, raw: str, to_panel: bool = False) -> bool:
    target = resolve_path(raw, state.session.cwd)
    if not target.is_dir():
        message = "La ruta no es un directorio existente."
        if to_panel:
            _line(state, f"  {message}")
        else:
            state.io.live(f"[ERROR] {message}", "error")
        return False
    state.session.cwd = str(target)
    message = f"[OK] path: {state.session.cwd}"
    if to_panel:
        _line(state, f"  {message}")
    else:
        state.io.live(message, "ok")
    return True


def menu_cd(state: ShellState, rest: str = "") -> None:
    """Cambia el path de la sesión actual; sin argumento pide una `ruta:`."""
    if rest:
        _apply_cd(state, rest)
        return
    while True:
        _line(state)
        _line(state, "  -- /cd --")
        _line(state, _state_row("path", state.session.cwd, 6))
        raw = _ask(state, "  ruta (vacío = volver): ")
        if not raw:
            return
        if _apply_cd(state, raw, to_panel=True):
            return


def menu_clear(state: ShellState) -> None:
    """Limpia solo la vista Z2: no elimina historial ni turnos."""
    state.io.clear_panel()


def menu_new(state: ShellState) -> None:
    if not _confirm(
        state,
        "/new",
        [f"  se guardará la sesión actual ({state.session.id}) y se creará una nueva"],
    ):
        return
    name = _ask(state, "  nombre (vacío = sin nombre): ")
    state.session.save(state.session_path)
    fresh = Session.new(
        state.session.cwd,
        state.session.mode,
        state.connection.model or None,
        nombre=name,
    )
    _replace_session(state.session, fresh)
    state.session_path = default_session_dir() / f"{fresh.id}.json"
    state.session.save(state.session_path)
    _line(state, f"  [OK] sesión nueva: {fresh.id}  path: {fresh.cwd}")


def _apply_config(state: ShellState, config: Config) -> None:
    """Aplica en caliente los ajustes que no requieren reiniciar."""
    state.connection.config = config
    state.connection.timeout = config.request_timeout
    setter = getattr(state.io, "set_config", None)
    if callable(setter):
        setter(config)


def _save_config_value(state: ShellState, config: Config, field: InlineField, value: object) -> bool:
    setattr(config, field.clave, value)
    try:
        state.store.save_config(config)
    except sqlite3.Error as exc:
        _line(state, f"  [WARN] No se pudo guardar config: {exc}")
        return False
    _apply_config(state, config)
    _line(state, f"  [OK] {field.etiqueta}: {field.display(value)}")
    return True


def _edit_config_field(state: ShellState, config: Config, field: InlineField, gesture: str) -> None:
    """Edición en el lugar (InlineEdit): gesto → paso o campo acotado."""
    current = getattr(config, field.clave)
    direction = 0
    if gesture == "enter" and field.kind == "choice":
        direction = 1
    elif gesture == "right" and field.kind != "path":
        direction = 1
    elif gesture == "left" and field.kind != "path":
        direction = -1

    if direction:
        value, open_field = field.step_value(current, direction)
        if not open_field:
            _save_config_value(state, config, field, value)
            return

    raw = _ask(state, field.field_prompt(current))
    if raw == "":
        return
    value, error = (
        (field.default, None)
        if raw == "-"
        else field.parse(raw, base=state.session.cwd)
    )
    if error:
        _line(state, f"  [WARN] {error}")
        return
    _save_config_value(state, config, field, value)


def _pick_config_field(state: ShellState) -> InlineField | None:
    """Modo plano: elige ajuste por número o etiqueta visible (sin claves internas)."""
    raw = _ask(state, "  número o nombre del ajuste (vacío para volver): ").strip()
    if not raw:
        return None
    if raw.isdigit():
        index = int(raw) - 1
        if 0 <= index < len(INLINE_CONFIG_FIELDS):
            return INLINE_CONFIG_FIELDS[index]
        _line(state, "  Número fuera de rango.")
        return None
    needle = _norm(raw)
    for field in INLINE_CONFIG_FIELDS:
        if needle == _norm(field.etiqueta):
            return field
    _line(state, "  Ajuste no reconocido.")
    return None


def menu_config(state: ShellState) -> None:
    # Puro Yoke: sin credenciales ni conexión (eso vive en /provider, /model, /effort).
    # Edición en el lugar (InlineEdit): en TUI Enter/→/← actúan sobre la fila
    # seleccionada y repintan sin cerrar; en modo plano se conserva `editar`.
    while True:
        config = state.store.get_config()
        _line(state)
        _line(state, "  -- /config --")
        for field in INLINE_CONFIG_FIELDS:
            _line(state, inline_row(field, getattr(config, field.clave)))
        _line(state)
        _line(state, "  [ volver ]")
        raw = state.io.ask("  > ")
        if raw.startswith("__inline:"):
            _, gesture, index = raw.split(":")
            field = INLINE_CONFIG_FIELDS[int(index) - 1]
            _edit_config_field(state, config, field, gesture)
            continue
        choice = raw.strip().lower()
        if choice in {"", "volver", "v", "q", "salir", "0"}:
            return
        if choice != "editar":
            _line(state, "  Opción no reconocida.")
            continue
        field = _pick_config_field(state)
        if field is None:
            continue
        _edit_config_field(state, config, field, "field")


def menu_effort(state: ShellState) -> None:
    while True:
        current = state.connection.reasoning_effort or "none"
        choice = _menu(
            state,
            "/effort",
            [(effort, effort) for effort in EFFORTS],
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
    "cd": menu_cd,
    "clear": menu_clear,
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
    if rest and name != "cd":
        _line(state, "  Los comandos usan submenú; sin argumentos.")
    try:
        if name == "cd":
            handler(state, rest)
        else:
            handler(state)
    except EOFError:
        pass
    return "ok"
