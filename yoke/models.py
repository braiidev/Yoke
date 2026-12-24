from __future__ import annotations

from dataclasses import dataclass, field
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


@dataclass
class Accion:
    tool: str
    arguments: dict
    resultado: str | None = None
    error: str | None = None
    estado: str = "ok"  # ok | error | rechazado

    def to_dict(self) -> dict:
        data = {
            "tool": self.tool,
            "arguments": self.arguments,
            "estado": self.estado,
        }
        if self.resultado is not None:
            data["resultado"] = self.resultado
        if self.error is not None:
            data["error"] = self.error
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "Accion":
        return cls(
            tool=data["tool"],
            arguments=data.get("arguments") or {},
            resultado=data.get("resultado"),
            error=data.get("error"),
            estado=data.get("estado", "ok"),
        )


@dataclass
class Turno:
    peticion: str
    acciones: list[Accion] = field(default_factory=list)
    resultado: str = ""
    degradacion: str | None = None  # unsupported | tool_inexistente (sin acciones)

    def to_dict(self) -> dict:
        data = {
            "peticion": self.peticion,
            "acciones": [a.to_dict() for a in self.acciones],
            "resultado": self.resultado,
        }
        if self.degradacion:
            data["degradacion"] = self.degradacion
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "Turno":
        return cls(
            peticion=data.get("peticion", ""),
            acciones=[Accion.from_dict(a) for a in data.get("acciones", [])],
            resultado=data.get("resultado", ""),
            degradacion=data.get("degradacion"),
        )
