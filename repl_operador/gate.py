from __future__ import annotations

from typing import Protocol

from .models import Proposal, ToolManifest

DEFAULT_PREAPPROVED: frozenset[str] = frozenset({"read", "search"})


class Gate(Protocol):
    def confirm(self, proposal: Proposal) -> bool: ...


class TerminalGate:
    def confirm(self, proposal: Proposal) -> bool:
        print("\n--- propuesta ---")
        print(f"acción: {proposal.tool} {proposal.arguments}")
        print(f"cwd: {proposal.cwd}")
        print(f"timeout: {proposal.timeout if proposal.timeout else 'sin límite'}")
        print(f"qué hace: {proposal.explanation}")
        print(f"riesgo: {proposal.risk.value}")
        try:
            answer = input("¿Aprobar? [s/N] ").strip().lower()
        except EOFError:
            return False
        return answer in {"s", "si", "sí", "y", "yes"}


class ScriptedGate:
    def __init__(self, answers: list[bool]) -> None:
        self.answers = list(answers)
        self.seen: list[Proposal] = []

    def confirm(self, proposal: Proposal) -> bool:
        self.seen.append(proposal)
        return self.answers.pop(0) if self.answers else False


def needs_approval(
    mode: str,
    preapproved: set[str] | frozenset[str],
    manifest: ToolManifest,
) -> bool:
    if mode == "manual":
        return True
    return manifest.name not in preapproved
