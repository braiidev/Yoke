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
    """Puerta humana: delega la interacción en la vista inyectada (v3)."""

    def __init__(self, view: object | None = None) -> None:
        self.view = view

    def confirm(self, proposal: Proposal) -> Decision:
        from .ui import PlainView

        view = self.view or PlainView()
        return view.confirm(proposal)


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


def _persistent_scope(store: object | None) -> bool:
    if store is None or not hasattr(store, "get_config"):
        return False
    return store.get_config().always_scope == "persistent"


def is_preapproved_always(
    session: Session, name: str, args: dict, store: object | None = None
) -> bool:
    key = action_key(name, args)
    if _persistent_scope(store):
        return key in store.always_allowed()  # type: ignore[attr-defined]
    return key in session.allowed_commands


def remember_always(
    session: Session, name: str, args: dict, store: object | None = None
) -> None:
    key = action_key(name, args)
    if _persistent_scope(store):
        store.remember_always_allowed(key)  # type: ignore[attr-defined]
        return
    if key not in session.allowed_commands:
        session.allowed_commands.append(key)
