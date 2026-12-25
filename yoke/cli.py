from __future__ import annotations

import argparse
import os
import sqlite3
from pathlib import Path

from . import __version__  # reexportado: tests y llamadores lo leen desde yoke.cli
from .connection import Connection, LiveClient, connection_from_env
from .db import Store
from .gate import TerminalGate
from .loop import InvalidPlanError, YokeError, emit, run_turn
from .menus import MenuIO, ShellState, dispatch
from .operators import OpenAIClient
from .registry import Registry
from .session import Session, default_session_dir
from .ui import PlainView, TooSmall, run_tui, should_use_tui


def _client_from_env(
    session: Session, store: Store | None = None
) -> OpenAIClient | None:
    """Precedencia: variable de entorno > Configuración en sqlite > default."""
    return connection_from_env(store or Store(), session).client()


def _status(state: ShellState) -> dict[str, str]:
    connected = state.connection.client() is not None
    return {
        "session": state.session.id,
        "mode": state.session.mode,
        "provider": (
            state.connection.provider
            or ("(config directa)" if connected else "(sin conexión)")
        ),
        "model": state.connection.model or "(sin modelo)",
        "path": state.session.cwd,
        "turnos": len(state.session.turnos),
        "herramientas": len(state.registry.active()),
    }


def _render_session_history(session: Session, view) -> None:
    """Restaura el historial visible de una sesión en la transcripción (Z1)."""
    if not session.turnos:
        return
    emit(view, f"[INFO] sesión restaurada: {len(session.turnos)} turnos", "info")
    for turno in session.turnos:
        emit(view, f"> {turno.peticion}", "")
        for accion in turno.acciones:
            from .loop import format_action, format_result
            emit(view, f"[RUN] {format_action(accion.tool, accion.arguments)}", "run")
            if accion.estado == "ok":
                emit(view, f"[OK] {format_result(accion)}", "ok")
            elif accion.estado == "rechazado":
                emit(view, f"[CANCEL] {format_action(accion.tool, accion.arguments)}", "cancel")
            else:
                emit(view, f"[ERROR] {format_result(accion)}", "error")
        if turno.degradacion:
            emit(view, f"[DEGRADADO] {turno.degradacion}", "degraded")
        if turno.resultado:
            emit(view, turno.resultado, "response")


def _banner(
    session: Session,
    session_path: Path,
    view,
    connection: Connection | None = None,
) -> None:
    view.banner(["Yoke está listo, ¿que hacemos hoy?"])
    if connection is not None and connection.client() is None:
        emit(
            view,
            "[INFO] sin conexión: usá /provider y /model para configurar el operador IA.",
            "info",
        )
    _render_session_history(session, view)


def _process_line(
    session: Session,
    registry: Registry,
    gate: TerminalGate,
    client,
    session_path: Path,
    line: str,
    store: Store | None = None,
    state: ShellState | None = None,
    view=None,
) -> str:
    stripped = line.strip()
    if not stripped:
        return "ok"

    if stripped.startswith("/"):
        parts = stripped.split(maxsplit=1)
        name = parts[0][1:].lower()
        rest = parts[1] if len(parts) > 1 else ""
        if state is None:
            resolved_store = store or Store()
            state = ShellState(
                store=resolved_store,
                registry=registry,
                session=session,
                session_path=session_path,
                connection=connection_from_env(resolved_store, session),
                gate=gate,
                io=view or MenuIO(),
            )
        return dispatch(state, name, rest)

    try:
        answer = run_turn(
            session,
            registry,
            gate,
            client,
            stripped,
            store=store,
            view=view,
        )
    except InvalidPlanError:
        # El aviso [DEGRADADO] ya se mostró en run_turn.
        return "ok"
    except YokeError as exc:
        emit(view, f"Error: {exc}")
        return "ok"
    emit(view, answer, "response")
    return "ok"


def _repl(state: ShellState, live_client: LiveClient) -> str:
    view = state.io
    view.set_status(**_status(state))
    while True:
        try:
            line = view.read_line("> ")
        except (EOFError, KeyboardInterrupt):
            view.live()
            return "done"
        try:
            if not line.strip():
                continue
            result = _process_line(
                state.session,
                state.registry,
                state.gate,
                live_client,
                state.session_path,
                line,
                store=state.store,
                state=state,
                view=view,
            )
            state.session.save(state.session_path)
            view.set_status(**_status(state))
            if result == "quit":
                return "done"
        except TooSmall:
            return "too_small"



def _last_session_for_cwd(cwd: str) -> Path | None:
    """Última sesión guardada para este cwd; None si no hay (o cwd distinto)."""
    directory = default_session_dir()
    if not directory.exists():
        return None
    target = str(Path(cwd).resolve())
    candidates: list[tuple[float, Path]] = []
    for path in directory.glob("*.json"):
        try:
            data = __import__("json").loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("cwd") == target:
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = 0.0
            candidates.append((mtime, path))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][1]
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="yoke")
    parser.add_argument("--session", type=Path, help="Archivo JSON de sesión.")
    parser.add_argument(
        "--mode", choices=["manual", "automatic"], default=None
    )
    parser.add_argument("--cwd", default=None)
    parser.add_argument("--once", help="Procesa una entrada y sale.")
    args = parser.parse_args(argv)

    store = Store()
    config = store.get_config()
    cwd = args.cwd or config.default_cwd or os.getcwd()
    mode = args.mode or config.default_mode or "manual"
    if not Path(cwd).is_dir():
        cwd = os.getcwd()

    if args.session and args.session.exists():
        session = Session.load(args.session)
        session_path = args.session
    else:
        session_path = args.session
        if session_path is None and config.restore_last_session:
            session_path = _last_session_for_cwd(cwd)
        if session_path and session_path.exists():
            session = Session.load(session_path)
        else:
            session = Session.new(cwd, mode)
            session_path = session_path or (
                default_session_dir() / f"{session.id}.json"
            )
            session.save(session_path)

    registry = Registry(store)
    connection = connection_from_env(store, session)
    live_client = LiveClient(connection)
    gate = TerminalGate()
    state = ShellState(
        store=store,
        registry=registry,
        session=session,
        session_path=session_path,
        connection=connection,
        gate=gate,
        io=PlainView(),
    )

    if args.once is not None:
        _process_line(
            session,
            registry,
            gate,
            live_client,
            session_path,
            args.once,
            store=store,
            state=state,
            view=state.io,
        )
        session.save(state.session_path)
        return 0

    result = None
    if should_use_tui():
        def _attach(tui_view):
            state.io = tui_view
            gate.view = tui_view
            tui_view.set_config(store.get_config())
            try:
                tui_view.history = store.load_prompt_history()
            except (OSError, sqlite3.Error) as exc:
                tui_view.history = []
                tui_view.live(f"[WARN] No se pudo cargar historial: {exc}", "warn")
            tui_view._persist_prompt_history = store.append_prompt_history
            _banner(session, state.session_path, tui_view, connection)
            return _repl(state, live_client)

        result = run_tui(_attach)

    if result != "done":
        # Sin TTY, TERM=dumb, NO_COLOR o pantalla chica: modo plano con el mismo estado.
        plain = PlainView()
        state.io = plain
        gate.view = plain
        _banner(session, state.session_path, plain, connection)
        _repl(state, live_client)

    session.save(state.session_path)
    print(f"\nsesión guardada: {state.session_path}")
    return 0
