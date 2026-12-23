from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .db import Store
from .gate import DEFAULT_PREAPPROVED, TerminalGate
from .loop import YokeError, run_turn
from .operators import OpenAIClient
from .registry import Registry
from .session import Session, default_session_dir

HELP = """\
Comandos:
  /discover <texto>       consultar el registro
  /tools                  herramientas disponibles
  /mode manual|automatic  política de aprobación
  /session                ruta y estado de la sesión
  /help                   esta ayuda
  /quit                   salir

Operador: IA (Yoke: selector + humanizador).
Manual: cada propuesta de herramienta se pausa y se aprueba.
Automático: lo preaprobado (read, search) corre sin pausa; el resto pausa.
"""


def _client_from_env(
    session: Session, store: Store | None = None
) -> OpenAIClient | None:
    """Precedencia: variable de entorno > Configuración en sqlite > default."""
    config = (store or Store()).get_config()
    api_key = os.environ.get("YOKE_API_KEY") or config.api_key
    model = (
        os.environ.get("YOKE_MODEL") or config.model or session.model
    )
    base_url = os.environ.get("YOKE_BASE_URL") or config.base_url
    if not api_key or not model:
        return None
    session.model = model
    try:
        timeout = float(os.environ.get("YOKE_TIMEOUT", "60"))
    except ValueError:
        timeout = 60.0
    reasoning_effort = (
        (os.environ.get("YOKE_REASONING_EFFORT") or "").strip()
        or config.reasoning_effort
    )
    return OpenAIClient(
        base_url,
        api_key,
        model,
        timeout=timeout,
        reasoning_effort=reasoning_effort,
    )


def _banner(session: Session, registry: Registry, session_path: Path) -> None:
    print(f"Yoke {__version__}")
    print(f"sesión: {session.id}  {session_path}")
    print(f"cwd: {session.cwd}")
    print(f"operador: IA ({session.model})  modo: {session.mode}")
    print("herramientas: " + ", ".join(m.name for m in registry.active()))
    print("escribí /help para comandos; /quit para salir.\n")


def _handle_control(
    session: Session,
    registry: Registry,
    session_path: Path,
    name: str,
    text: str,
) -> None:
    text = text.strip()
    if name == "help":
        print(HELP)
    elif name == "tools":
        for manifest in registry.active():
            print(
                f"- {manifest.name} [{manifest.risk.value}]: "
                f"{manifest.description}"
            )
    elif name == "discover":
        if not text:
            print("Uso: /discover <texto>")
            return
        results = registry.discover(text)
        session.log("discovery", query=text, found=bool(results))
        if not results:
            print("Herramienta inexistente.")
            return
        for manifest in results:
            print(f"- {manifest.name}: {manifest.description}")
    elif name == "mode":
        if text not in {"manual", "automatic", "auto"}:
            print("Uso: /mode manual|automatic")
            return
        session.mode = "automatic" if text == "auto" else text
        session.log("mode_change", mode=session.mode)
        print(f"modo: {session.mode}")
    elif name == "session":
        print(f"id: {session.id}")
        print(f"ruta: {session_path}")
        print(f"eventos: {len(session.events)}  turno: {session.turn}")
        print(f"modo: {session.mode}  modelo: {session.model}")
    else:
        print(f"Comando desconocido: /{name}. Usá /help.")


def _process_line(
    session: Session,
    registry: Registry,
    gate: TerminalGate,
    client: OpenAIClient,
    session_path: Path,
    line: str,
    store: Store | None = None,
) -> str:
    stripped = line.strip()
    if not stripped:
        return "ok"

    if stripped.startswith("/"):
        parts = stripped.split(maxsplit=1)
        name = parts[0][1:].lower()
        rest = parts[1] if len(parts) > 1 else ""
        if name in {"quit", "exit"}:
            return "quit"
        _handle_control(session, registry, session_path, name, rest)
        return "ok"

    try:
        answer = run_turn(
            session,
            registry,
            gate,
            client,
            stripped,
            DEFAULT_PREAPPROVED,
            store=store,
        )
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

    store = Store()
    registry = Registry(store)
    client = _client_from_env(session, store)
    if client is None:
        print(
            "Operador IA sin configuración: definí YOKE_API_KEY y "
            "YOKE_MODEL, o usá /connect.",
            file=sys.stderr,
        )
        return 2

    gate = TerminalGate()

    if args.once is not None:
        _process_line(
            session, registry, gate, client, session_path, args.once, store=store
        )
        session.turn += 1
        session.save(session_path)
        return 0

    _banner(session, registry, session_path)
    while True:
        try:
            line = input("> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line.strip():
            continue
        result = _process_line(
            session, registry, gate, client, session_path, line, store=store
        )
        if result == "quit":
            break
        session.turn += 1
        session.save(session_path)

    session.save(session_path)
    print(f"\nsesión guardada: {session_path}")
    return 0
