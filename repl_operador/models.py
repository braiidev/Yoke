from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Risk(str, Enum):
    READ = "read"
    WRITE = "write"
    EXEC = "exec"
    NET = "net"


@dataclass(frozen=True)
class ToolManifest:
    name: str
    description: str
    parameters: dict
    risk: Risk
    tags: tuple[str, ...] = ()
    kind: str = "builtin"
    command: str | None = None
    help_source: str | None = None


@dataclass
class Proposal:
    tool: str
    arguments: dict
    cwd: str
    timeout: int | None
    explanation: str
    risk: Risk


@dataclass
class Event:
    type: str
    turn: int
    ts: float
    payload: dict

    def to_dict(self) -> dict:
        return {
            "type": self.type,
            "turn": self.turn,
            "ts": self.ts,
            "payload": self.payload,
        }
