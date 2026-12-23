from __future__ import annotations

import json
from typing import Protocol

from .models import Proposal, Risk, ToolManifest
from .session import Session

Decision = str  # "once" | "always" | "cancel"


def action_key(name: str, args: dict) -> str:
    """Identidad exacta de una acción (comando exacto como string para bash)."""
    return name + "\0" + json.dumps(args, sort_keys=True, ensure_ascii=False)


def needs_approval(mode: str, manifest: ToolManifest) -> bool:
    if mode == "manual":
        return True
    # Automático: preaprueba READ y WRITE; EXEC y NET requieren confirmación.
    return manifest.risk not in (Risk.READ, Risk.WRITE)


class Gate(Protocol):
    def confirm(self, proposal: Proposal) -> Decision: ...


class TerminalGate:
    def confirm(self, proposal: Proposal) -> Decision:
        print()
        print("  [!] riesgo alto - confirmar ejecución")
        print(f"      cwd: {proposal.cwd}")
        print()
        print("      [ once ]  [ always ]  [ cancel ]")
        print()
        try:
            answer = input("  > ").strip().lower()
        except EOFError:
            return "cancel"
        if answer in {"always", "a", "siempre"}:
            return "always"
        if answer in {"once", "o", "una", "s", "si", "sí", "y", "yes"}:
            return "once"
        return "cancel"


class ScriptedGate:
    def __init__(self, answers: list[Decision | bool]) -> None:
        # Compat: True -> once, False -> cancel
        normalized: list[Decision] = []
        for a in answers:
            if a is True:
                normalized.append("once")
            elif a is False:
                normalized.append("cancel")
            else:
                normalized.append(a)
        self.answers = normalized
        self.seen: list[Proposal] = []

    def confirm(self, proposal: Proposal) -> Decision:
        self.seen.append(proposal)
        return self.answers.pop(0) if self.answers else "cancel"


def is_preapproved_always(session: Session, name: str, args: dict) -> bool:
    return action_key(name, args) in session.allowed_commands


def remember_always(session: Session, name: str, args: dict) -> None:
    key = action_key(name, args)
    if key not in session.allowed_commands:
        session.allowed_commands.append(key)
