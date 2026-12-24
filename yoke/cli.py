from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .connection import Connection, LiveClient, connection_from_env
from .db import Store
from .gate import TerminalGate
from .loop import InvalidPlanError, YokeError, run_turn
from .menus import MenuIO, ShellState, dispatch
from .operators import OpenAIClient
from .registry import Registry
from .session import Session, default_session_dir


def _client_from_env(
    session: Session, store: Store | None = None
) -> OpenAIClient | None:
    """Precedencia: variable de entorno > Configuración en sqlite > default."""
    return connection_from_env(store or Store(), session).client()


def _banner(session: Session, registry: Registry, session_path: Path) -> None:
    print(f"Yoke {__version__}")
    print(f"sesión: {session.id}  {session_path}")
    print(f"cwd: {session.cwd}")
    print(f"operador: IA ({session.model})  modo: {session.mode}")
    print("herramientas: " + ", ".join(m.name for m in registry.active()))
    print("escribí /help para comandos; /quit para salir.\n")


def _process_line(
    session: Session,
    registry: Registry,
    gate: TerminalGate,
    client,
    session_path: Path,
    line: str,
    store: Store | None = None,
    state: ShellState | None = None,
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
                io=MenuIO(),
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
        )
    except InvalidPlanError:
        # El aviso [DEGRADADO] ya se imprimió en run_turn.
        return "ok"
    except YokeError as exc:
        print(f"Error: {exc}")
        return "ok"
    print(answer)
    return "ok"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="yoke")
    parser.add_argument("--session", type=Path, help="Archivo JSON de sesión.")
    parser.add_argument(
        "--mode", choices=["manual", "automatic"], default="manual"
    )
    parser.add_argument("--cwd", default=os.getcwd())
    parser.add_argument("--once", help="Procesa una entrada y sale.")
    args = parser.parse_args(argv)

    if args.session and args.session.exists():
        session = Session.load(args.session)
        session_path = args.session
    else:
        session = Session.new(args.cwd, args.mode)
        session_path = args.session or (
            default_session_dir() / f"{session.id}.json"
        )
        session.save(session_path)

    store = Store()
    registry = Registry(store)
    connection = connection_from_env(store, session)
    live_client = LiveClient(connection)
    if connection.client() is None:
        print(
            "Operador IA sin configuración: definí YOKE_API_KEY y "
            "YOKE_MODEL, o usá /provider y /model.",
            file=sys.stderr,
        )
        return 2

    gate = TerminalGate()
    state = ShellState(
        store=store,
        registry=registry,
        session=session,
        session_path=session_path,
        connection=connection,
        gate=gate,
        io=MenuIO(),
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
        )
        session.save(state.session_path)
        return 0

    _banner(session, registry, state.session_path)
    while True:
        try:
            line = input("> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line.strip():
            continue
        result = _process_line(
            session,
            registry,
            gate,
            live_client,
            session_path,
            line,
            store=store,
            state=state,
        )
        if result == "quit":
            break
        session.save(state.session_path)

    session.save(state.session_path)
    print(f"\nsesión guardada: {state.session_path}")
    return 0
