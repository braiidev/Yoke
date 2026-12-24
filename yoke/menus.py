from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .connection import (
    Connection,
    activate_provider,
    mask_key,
    set_effort,
    set_model,
)
from .db import Provider, Store
from .gate import TerminalGate
from .operators import ModelError, fetch_models
from .registry import Registry
from .session import Session, default_session_dir

EFFORTS = ("none", "low", "medium", "high")

HELP = """\
Comandos (sin argumentos; cada uno abre su submenú):
  /help       lista de comandos
  /tools      catálogo de herramientas (sqlite)
  /discover   búsqueda léxica de herramientas
  /mode       política de aprobación (manual / automatic)
  /provider   gestionar proveedores y conexión
  /model      modelo del provider activo
  /session    estado y navegación de sesiones
  /history    turnos de la sesión actual
  /new        crear sesión nueva
  /config     ajustes de Yoke (sin credenciales; por definir)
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


def menu_tools(state: ShellState) -> None:
    lines = [
        f"  - {manifest.name} [{manifest.risk.value}]: {manifest.description}"
        for manifest in state.registry.active()
    ]
    _menu(state, "/tools", [], lines)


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
                _line(state, f"  - {manifest.name}: {manifest.description}")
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
            name = _pick(
                state,
                "  nombre o número del provider (vacío para volver): ",
                [p.name for p in providers],
            )
            if not name:
                continue
            provider = state.store.get_provider(name)
            if provider is None:
                _line(state, "  Provider inexistente.")
                continue
            _activate(state, provider)
        elif choice == "agregar":
            _add_provider(state, providers)
        elif choice == "editar":
            _edit_provider(state, providers)
        elif choice == "eliminar":
            _delete_provider(state, providers)


def _add_provider(state: ShellState, providers: list[Provider]) -> None:
    name = _ask(state, "  nombre (vacío para cancelar): ")
    if not name:
        return
    if any(p.name == name for p in providers):
        _line(state, "  Ese provider ya existe.")
        return
    base_url = _ask(state, "  base_url (vacío para cancelar): ")
    if not base_url:
        return
    api_key = _ask(state, "  api_key (Enter = vacía): ")
    effort = _choose_effort(state, None)
    provider = Provider(
        name=name, base_url=base_url, api_key=api_key, reasoning_effort=effort
    )
    state.store.save_provider(provider)
    _line(state, f"  [OK] provider agregado: {name}")
    if not state.connection.provider:
        _activate(state, provider)


def _edit_provider(state: ShellState, providers: list[Provider]) -> None:
    name = _pick(
        state,
        "  nombre o número a editar (vacío para volver): ",
        [p.name for p in providers],
    )
    if not name:
        return
    provider = state.store.get_provider(name)
    if provider is None:
        _line(state, "  Provider inexistente.")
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
        state.store.save_config(state.connection.to_config())
    _line(state, f"  [OK] provider actualizado: {provider.name}")


def _delete_provider(state: ShellState, providers: list[Provider]) -> None:
    name = _pick(
        state,
        "  nombre o número a eliminar (vacío para volver): ",
        [p.name for p in providers],
    )
    if not name:
        return
    if name == state.connection.provider:
        _line(
            state,
            "  No se puede eliminar el provider activo; seleccioná otro primero.",
        )
        return
    if state.store.delete_provider(name):
        _line(state, f"  [OK] provider eliminado: {name}")
    else:
        _line(state, "  Provider inexistente.")


def menu_model(state: ShellState) -> None:
    conn = state.connection
    while True:
        _line(state)
        _line(state, "  -- /model --")
        _line(state, f"  provider: {conn.provider or '(config directa)'}  {conn.base_url}")
        _line(state, f"  current: * {conn.model or '(sin modelo)'}")
        try:
            models = state.models_fn(conn.base_url, conn.api_key, conn.timeout)
        except ModelError as exc:
            _line(state, f"  No se pudieron listar modelos: {exc}")
            models = []
        if models:
            _line(state)
            for index, model_id in enumerate(models, 1):
                mark = "*" if model_id == conn.model else " "
                _line(state, f"  {mark} [{index}] {model_id}")
            choice = _menu(
                state, "/model", [("seleccionar", "seleccionar")]
            )
            if choice == "seleccionar":
                selected = _pick(
                    state, "  número o id del modelo (vacío para volver): ", models
                )
                if selected:
                    set_model(state.store, conn, state.session, selected)
                    _line(state, f"  [OK] modelo: {selected}")
        else:
            choice = _menu(
                state, "/model", [("ingresar", "ingresar manualmente")]
            )
            if choice == "ingresar":
                selected = _ask(state, "  id del modelo (vacío para cancelar): ")
                if selected:
                    set_model(state.store, conn, state.session, selected)
                    _line(state, f"  [OK] modelo: {selected}")
        if choice is None:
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
    for index, turno in enumerate(turnos, 1):
        lines.append(f"  [{index}] {turno.peticion[:120]}")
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
    _menu(state, "/history", [], lines)


def menu_new(state: ShellState) -> None:
    choice = _menu(
        state,
        "/new",
        [("confirmar", "confirmar")],
        [f"  se guardará la sesión actual ({state.session.id}) y se creará una nueva"],
    )
    if choice != "confirmar":
        return
    state.session.save(state.session_path)
    fresh = Session.new(
        state.session.cwd, state.session.mode, state.connection.model or None
    )
    _replace_session(state.session, fresh)
    state.session_path = default_session_dir() / f"{fresh.id}.json"
    state.session.save(state.session_path)
    _line(state, f"  [OK] sesión nueva: {fresh.id}  cwd: {fresh.cwd}")


def menu_config(state: ShellState) -> None:
    # Puro Yoke: sin credenciales ni conexión (eso vive en /provider, /model, /effort).
    _menu(
        state,
        "/config",
        [],
        [
            "  Ajustes generales de Yoke (sonidos, themes, carpeta default, modo, etc.).",
            "  Sin definir todavía; la conexión se gestiona en /provider, /model y /effort.",
        ],
    )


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
