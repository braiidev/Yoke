from __future__ import annotations

import json
from dataclasses import dataclass, field

from .gate import needs_approval
from .models import Proposal, Risk
from .operators import ModelError
from .registry import Registry
from .session import Session
from .tools import ToolError, execute

MAX_REQUESTS = 3
UNSUPPORTED_PREFIX = "No se pudo manejar la petición: "

HUMANIZER_PROMPT = (
    "Sos el Humanizador de Yoke. Recibís la petición original del usuario y "
    "las peticiones separadas con su resultado real.\n"
    "Reglas:\n"
    "- Redactá una sola respuesta final en español, clara y breve.\n"
    "- No inventes: usá solo los resultados reales; si hay rechazo, error o "
    "salida vacía, decilo tal cual.\n"
    '- Para entradas kind "chat", respondé la conversación normalmente sin '
    "herramientas.\n"
    f'- Para entradas kind "unsupported", respondé exactamente '
    f'"{UNSUPPORTED_PREFIX}<text>".\n'
    "- Respetá el orden de las peticiones."
)


class YokeError(Exception):
    pass


class PlanError(Exception):
    pass


@dataclass(frozen=True)
class Request:
    text: str
    kind: str
    tool: str | None = None
    arguments: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        data: dict = {"text": self.text, "kind": self.kind}
        if self.kind == "tool":
            data["tool"] = self.tool
            data["arguments"] = self.arguments
        return data


def _args_summary(manifest) -> str:
    props = manifest.parameters.get("properties", {})
    required = set(manifest.parameters.get("required", []))
    parts = []
    for name, spec in props.items():
        suffix = "" if name in required else "?"
        kind = spec.get("type", "any")
        parts.append(f"{name}{suffix}:{kind}")
    return ", ".join(parts) or "sin argumentos"


def selector_prompt(registry: Registry) -> str:
    lines = [
        "Sos el selector de Yoke, el orquestador de este REPL.",
        "Recibís la conversación y el último mensaje del usuario. Decidí cómo "
        "atender cada petición usando solo las herramientas registradas.",
        "",
        "Herramientas registradas (argumento?: opcional):",
    ]
    for manifest in registry.active():
        lines.append(
            f"- {manifest.name}({_args_summary(manifest)}): {manifest.description}"
        )
    lines.extend(
        [
            "",
            "Respondé SOLO un objeto JSON con esta forma:",
            '{"requests":[{"text":"...","kind":"tool","tool":"read",'
            '"arguments":{"path":"..."}}]}',
            "Reglas:",
            "- Una entrada por petición.",
            "- Si el usuario concatenó 2 o 3 peticiones, separalas en orden de "
            "escritura; máximo 3, un solo nivel, sin anidar.",
            '- kind "tool": una herramienta registrada puede cumplir la '
            "petición; incluí tool y arguments.",
            '- kind "chat": corresponde conversar sin herramienta.',
            '- kind "unsupported": ninguna herramienta registrada puede '
            "cumplir la petición.",
            "- No inventes herramientas ni datos.",
            "- NO uses el formato de llamada a función nativa (nunca "
            '{"name":..., "arguments":...} suelto). Tu única salida válida '
            'es el objeto {"requests":[...]} descrito arriba, como texto plano.',
        ]
    )
    return "\n".join(lines)


def parse_plan(content: str | None) -> list[Request]:
    raw = (content or "").strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end < start:
        raise PlanError("Respuesta inválida del selector: no es JSON.")
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as exc:
        raise PlanError(f"Respuesta inválida del selector: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("requests"), list):
        raise PlanError("Respuesta inválida del selector: falta requests.")
    items = data["requests"]
    if not items:
        raise PlanError("Respuesta inválida del selector: plan vacío.")
    if len(items) > MAX_REQUESTS:
        raise PlanError(
            f"Máximo {MAX_REQUESTS} peticiones concatenadas por mensaje."
        )
    result: list[Request] = []
    for item in items:
        if not isinstance(item, dict):
            raise PlanError(
                "Respuesta inválida del selector: petición no es objeto."
            )
        text = item.get("text")
        kind = item.get("kind")
        if not isinstance(text, str) or not text.strip():
            raise PlanError(
                "Respuesta inválida del selector: falta text."
            )
        if kind not in ("tool", "chat", "unsupported"):
            raise PlanError(
                "Respuesta inválida del selector: kind inválido."
            )
        if kind == "tool":
            tool = item.get("tool")
            args = item.get("arguments") or {}
            if not isinstance(tool, str) or not tool:
                raise PlanError(
                    "Respuesta inválida del selector: falta tool."
                )
            if not isinstance(args, dict):
                raise PlanError(
                    "Respuesta inválida del selector: arguments debe ser objeto."
                )
            result.append(
                Request(text=text.strip(), kind=kind, tool=tool, arguments=args)
            )
        else:
            result.append(Request(text=text.strip(), kind=kind))
    return result


def run_tool(
    session: Session,
    registry: Registry,
    gate,
    name: str,
    args: dict,
    preapproved: set[str] | frozenset[str],
) -> str:
    manifest = registry.get(name)
    if manifest is None:
        session.log("discovery", query=name, found=False)
        return f"Herramienta inexistente: {name}."

    timeout = 60 if manifest.risk in (Risk.EXEC, Risk.NET) else None
    proposal = Proposal(
        tool=name,
        arguments=args,
        cwd=session.cwd,
        timeout=timeout,
        explanation=manifest.description,
        risk=manifest.risk,
    )
    session.log(
        "proposal",
        tool=name,
        arguments=args,
        cwd=session.cwd,
        timeout=timeout,
        explanation=manifest.description,
        risk=manifest.risk.value,
    )

    if needs_approval(session.mode, preapproved, manifest):
        approved = gate.confirm(proposal)
        session.log("approval", tool=name, approved=approved, by="human")
        if not approved:
            session.log("rejection", tool=name)
            return "Rechazado por el humano."

    try:
        output = execute(name, args, session.cwd)
    except ToolError as exc:
        session.log("error", tool=name, message=str(exc))
        return f"Error: {exc}"

    session.log("execution", tool=name, status="ok")
    session.log("result", tool=name, output=output[:2000])
    return output


def _model_call(session: Session, client, messages: list[dict]) -> str:
    try:
        return client.chat(messages) or ""
    except ModelError as exc:
        session.log("error", message=str(exc))
        raise YokeError(f"Error del modelo: {exc}") from exc


def run_turn(
    session: Session,
    registry: Registry,
    gate,
    client,
    user_text: str,
    preapproved: set[str] | frozenset[str],
) -> str:
    session.messages.append({"role": "user", "content": user_text})
    session.log("user_message", text=user_text)

    selector_messages = [
        {"role": "system", "content": selector_prompt(registry)},
        *session.messages,
    ]
    raw = _model_call(session, client, selector_messages)
    session.log("selector_response", content=raw[:2000])
    try:
        requests = parse_plan(raw)
    except PlanError as exc:
        session.log("error", message=str(exc))
        raise YokeError(str(exc)) from exc
    session.log(
        "plan", requests=[request.to_dict() for request in requests]
    )

    outcomes: list[dict] = []
    for request in requests:
        if request.kind != "tool":
            outcomes.append({"request": request.text, "kind": request.kind})
            continue
        if registry.get(request.tool or "") is None:
            session.log("discovery", query=request.tool or "", found=False)
            outcomes.append(
                {
                    "request": request.text,
                    "kind": "unsupported",
                    "note": f"Herramienta inexistente: {request.tool}.",
                }
            )
            continue
        output = run_tool(
            session,
            registry,
            gate,
            request.tool or "",
            request.arguments,
            preapproved,
        )
        outcomes.append(
            {
                "request": request.text,
                "kind": "tool",
                "tool": request.tool,
                "result": output,
            }
        )

    if len(outcomes) == 1 and outcomes[0]["kind"] == "unsupported":
        final = f"{UNSUPPORTED_PREFIX}{outcomes[0]['request']}"
    else:
        payload = {"original": user_text, "outcomes": outcomes}
        humanizer_messages = [
            {"role": "system", "content": HUMANIZER_PROMPT},
            {
                "role": "user",
                "content": json.dumps(payload, ensure_ascii=False),
            },
        ]
        final = _model_call(session, client, humanizer_messages).strip()
        final = final or "(sin respuesta)"
        session.log("humanizer_message", content=final)

    session.messages.append({"role": "assistant", "content": final})
    session.log("assistant_message", content=final)
    return final
