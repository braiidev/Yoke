from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .models import Event, Turno


def default_session_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "yoke" / "sessions"


@dataclass
class Session:
    id: str
    cwd: str
    mode: str
    model: str | None = None
    turn: int = 0
    events: list[Event] = field(default_factory=list)
    messages: list[dict] = field(default_factory=list)  # respaldo legible; el modelo nunca lo ve
    turnos: list[Turno] = field(default_factory=list)
    allowed_commands: list[str] = field(default_factory=list)  # always: comandos exactos, vida de sesión
    nombre: str = ""

    @classmethod
    def new(
        cls,
        cwd: str,
        mode: str = "manual",
        model: str | None = None,
        nombre: str = "",
    ) -> "Session":
        return cls(
            id=uuid.uuid4().hex[:12],
            cwd=str(Path(cwd).resolve()),
            mode=mode,
            nombre=nombre,
            model=model,
        )

    def log(self, event_type: str, **payload) -> None:
        self.events.append(
            Event(type=event_type, turn=self.turn, ts=time.time(), payload=payload)
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "cwd": self.cwd,
            "mode": self.mode,
            "nombre": self.nombre,
            "model": self.model,
            "turn": self.turn,
            "events": [event.to_dict() for event in self.events],
            "messages": self.messages,
            "turnos": [t.to_dict() for t in self.turnos],
            "allowed_commands": self.allowed_commands,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Session":
        return cls(
            id=data["id"],
            cwd=data["cwd"],
            mode=data.get("mode", "manual"),
            nombre=data.get("nombre", ""),
            model=data.get("model"),
            turn=data.get("turn", 0),
            events=[Event(**event) for event in data.get("events", [])],
            messages=data.get("messages", []),
            turnos=[Turno.from_dict(t) for t in data.get("turnos", [])],
            allowed_commands=data.get("allowed_commands", []),
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path) -> "Session":
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
