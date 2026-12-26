from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from .db import Store
from .gate import is_preapproved_always, needs_approval, remember_always
from .models import Accion, Proposal, Risk, Turno
from .operators import ModelError, TransientModelError
from .registry import Registry
from .session import Session
from .tools import ToolError, execute

MAX_REQUESTS = 3
UNSUPPORTED_PREFIX = "No se pudo manejar la petición: "

HUMANIZER_PROMPT = (
    "Tarea: redactar la respuesta final para el usuario.\n"
    "Recibís la petición original y las acciones ejecutadas con su resultado real.\n"
    "Reglas:\n"
    "- Redactá una sola respuesta final en español, clara y breve.\n"
    "- No inventes: usá solo los resultados reales. Preferí decir que no sabés "
    "antes que inventar; si hay rechazo, error o salida vacía, decilo tal cual.\n"
    '- Para entradas kind "chat", respondé la conversación normalmente sin '
    "herramientas.\n"
    f'- Para entradas kind "unsupported", respondé exactamente '
    f'"{UNSUPPORTED_PREFIX}<text>".\n'
    "- Respetá el orden de las peticiones."
)


class YokeError(Exception):
    pass


class InvalidPlanError(YokeError):
    """Plan inválido: ya se mostró en vista y no persiste nada de la sesión."""


class PlanError(Exception):
    pass


def emit(view, text: str = "", style: str = "") -> None:
    """Escribe en la vista inyectada; sin vista, igual que `print` (modo plano)."""
    if view is None:
        print(text)
    else:
        view.live(text, style)


def _waiting(view, text: str | None) -> None:
    """Línea transitoria de espera en la TUI; en vista sin `waiting`, no-op."""
    if view is None:
        return
    waiting = getattr(view, "waiting", None)
    if callable(waiting):
        waiting(text)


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


def format_action(name: str, args: dict) -> str:
    if name == "read":
        return f"read: {args.get('path', '')}"
    if name == "write":
        return f"write: {args.get('path', '')}"
    if name == "edit":
        return f"edit: {args.get('path', '')}"
    if name == "search":
        query = args.get("query", "")
        path = args.get("path", ".")
        return f'search: "{query}" en {path}'
    if name == "list":
        return f"list: {args.get('path', '.')}"
    if name == "bash":
        return f"bash: {args.get('command', '')}"
    # fallback genérico
    parts = " ".join(f"{k}={v!r}" for k, v in args.items())
    return f"{name}: {parts}".strip()


def format_result(accion: Accion) -> str:
    if accion.estado == "rechazado":
        return "cancelado"
    if accion.estado == "error":
        return accion.error or "error"
    out = accion.resultado or ""
    if accion.tool == "search":
        return out.splitlines()[0] if out else "0 coincidencias"
    if accion.tool == "bash":
        # primera línea trae "código: N"
        return out.splitlines()[0] if out else "(sin salida)"
    if accion.tool in ("read", "write", "edit", "list"):
        return out.splitlines()[0] if out else "ok"
    # fallback
    line = out.splitlines()[0] if out else "ok"
    return line[:120]


def selector_prompt(registry: Registry) -> str:
    lines = [
        "Tarea: decidir cómo atender la petición del usuario usando solo las "
        "herramientas registradas.",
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
            "petición; incluí tool y arguments, usando exactamente los nombres, "
            "tipos y argumentos obligatorios declarados.",
            '- kind "chat": corresponde conversar sin herramienta.',
            '- kind "unsupported": ninguna herramienta registrada puede '
            "cumplir la petición.",
            "- NO uses el formato de llamada a función nativa (nunca "
            '{"name":..., "arguments":...} suelto). Tu única salida válida '
            'es el objeto {"requests":[...]} descrito arriba, como texto plano.',
        ]
    )
    return "\n".join(lines)


def _turno_context(turno: Turno) -> dict:
    return {
        "peticion": turno.peticion,
        "acciones": [a.to_dict() for a in turno.acciones],
        "resultado": turno.resultado,
    }


def selector_user_message(
    registry: Registry, previous: Turno | None, user_text: str
) -> str:
    payload = {
        "catalogo": [m.name for m in registry.active()],
        "turno_anterior": _turno_context(previous) if previous else None,
        "peticion": user_text,
    }
    return (
        selector_prompt(registry)
        + "\n\nContexto (JSON):\n"
        + json.dumps(payload, ensure_ascii=False)
    )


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


_JSON_TYPES: dict[str, object] = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
    "null": type(None),
}


def _matches_type(value: object, expected: str) -> bool:
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    py_type = _JSON_TYPES.get(expected)
    if isinstance(py_type, tuple):
        return isinstance(value, py_type)
    return isinstance(value, py_type) if isinstance(py_type, type) else True


def validate_plan(requests: list[Request], registry: Registry) -> None:
    """Valida arguments contra el manifiesto antes de proponer/gatear.

    Un `tool` inexistente se deja pasar a propósito: `run_turn` ya lo atiende
    con el atajo `unsupported` sin Humanizador, sin ejecutar nada.
    """
    for request in requests:
        if request.kind != "tool":
            continue
        manifest = registry.get(request.tool or "")
        if manifest is None:
            continue
        schema = manifest.parameters or {}
        props = schema.get("properties") or {}
        required = schema.get("required") or []
        args = request.arguments
        missing = [key for key in required if key not in args]
        if missing:
            raise PlanError(
                f"{manifest.name}: faltan argumentos obligatorios: {', '.join(missing)}."
            )
        if schema.get("additionalProperties") is False:
            extra = [key for key in args if key not in props]
            if extra:
                raise PlanError(
                    f"{manifest.name}: argumentos no declarados: {', '.join(extra)}."
                )
        for key, value in args.items():
            spec = props.get(key)
            if not isinstance(spec, dict):
                continue
            expected = spec.get("type")
            if isinstance(expected, str) and not _matches_type(value, expected):
                raise PlanError(
                    f"{manifest.name}.{key}: se esperaba tipo {expected}."
                )
            if "enum" in spec and value not in spec["enum"]:
                raise PlanError(f"{manifest.name}.{key}: valor fuera de enum.")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if "minimum" in spec and value < spec["minimum"]:
                    raise PlanError(
                        f"{manifest.name}.{key}: menor que {spec['minimum']}."
                    )
                if "maximum" in spec and value > spec["maximum"]:
                    raise PlanError(
                        f"{manifest.name}.{key}: mayor que {spec['maximum']}."
                    )


def run_tool(
    session: Session,
    registry: Registry,
    gate,
    name: str,
    args: dict,
    store: Store | None = None,
    view=None,
) -> Accion:
    manifest = registry.get(name)
    if manifest is None:
        session.log("discovery", query=name, found=False)
        accion = Accion(
            tool=name,
            arguments=args,
            error=f"Herramienta inexistente: {name}.",
            estado="error",
        )
        emit(view, f"  [ERROR] {name}: {accion.error}", "error")
        if store is not None:
            store.log_execution(
                session.id, time.time(), name, args, accion.error or "", "error"
            )
        return accion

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

    emit(view)
    emit(view, f"  [RUN] {format_action(name, args)}", "run")

    if needs_approval(session.mode, manifest) and not is_preapproved_always(
        session, name, args, store
    ):
        decision = gate.confirm(proposal)
        session.log("approval", tool=name, approved=decision != "cancel", decision=decision, by="human")
        if decision == "cancel":
            session.log("rejection", tool=name)
            accion = Accion(
                tool=name,
                arguments=args,
                error="Rechazado por el humano.",
                estado="rechazado",
            )
            emit(view, f"  [CANCEL] {format_action(name, args)}", "cancel")
            if store is not None:
                store.log_execution(
                    session.id,
                    time.time(),
                    name,
                    args,
                    accion.error or "",
                    "rechazado",
                )
            return accion
        if decision == "always":
            remember_always(session, name, args, store)

    error: ToolError | None = None
    output = ""
    try:
        _waiting(view, "Trabajando")
        output = execute(name, args, session.cwd)
    except ToolError as exc:
        error = exc
    finally:
        _waiting(view, None)
    if error is not None:
        session.log("error", tool=name, message=str(error))
        accion = Accion(tool=name, arguments=args, error=str(error), estado="error")
        emit(view, f"  [ERROR] {accion.error}", "error")
        if store is not None:
            store.log_execution(
                session.id, time.time(), name, args, accion.error or "", "error"
            )
        return accion

    session.log("execution", tool=name, status="ok")
    session.log("result", tool=name, output=output[:2000])
    accion = Accion(tool=name, arguments=args, resultado=output, estado="ok")
    emit(view, f"  [OK]  {format_result(accion)}", "ok")
    if store is not None:
        store.log_execution(session.id, time.time(), name, args, output, "ok")
    return accion


RETRY_DELAYS = (2.0, 4.0, 8.0)


def _model_call(
    session: Session,
    client,
    messages: list[dict],
    store: Store | None = None,
    view=None,
    waiting: str = "Pensando",
) -> str:
    mode = store.get_config().retry_mode if store is not None else "auto"
    delays = RETRY_DELAYS if mode == "auto" else ()
    total = len(delays) + 1
    last: TransientModelError | None = None
    _waiting(view, waiting)
    try:
        for attempt in range(total):
            try:
                return client.chat(messages) or ""
            except TransientModelError as exc:
                last = exc
                if attempt < len(delays):
                    _waiting(view, f"Reintentando {attempt + 1}/{len(delays)}")
                    time.sleep(delays[attempt])
                    continue
            except ModelError as exc:
                session.log("error", message=str(exc))
                raise YokeError(f"Error del modelo: {exc}") from exc
        assert last is not None
        session.log("error", message=str(last))
        detail = f"{last} (tras {total} intentos)" if total > 1 else str(last)
        raise YokeError(f"Error del modelo: {detail}") from last
    finally:
        _waiting(view, None)


def run_turn(
    session: Session,
    registry: Registry,
    gate,
    client,
    user_text: str,
    store: Store | None = None,
    view=None,
) -> str:
    previous = session.turnos[-1] if session.turnos else None
    selector_messages = [
        {
            "role": "user",
            "content": selector_user_message(registry, previous, user_text),
        }
    ]
    raw = _model_call(
        session, client, selector_messages, store=store,
        view=view, waiting="Pensando",
    )
    try:
        requests = parse_plan(raw)
        validate_plan(requests, registry)
    except PlanError as exc:
        # Sin mutar session: un plan inválido no persiste user_message ni eventos.
        emit(view, f"  [DEGRADADO] plan inválido: {exc}", "degraded")
        raise InvalidPlanError(str(exc)) from exc

    # Plan degradado: ninguna petición del plan tiene una herramienta ejecutable.
    degraded = [
        r
        for r in requests
        if r.kind == "unsupported"
        or (r.kind == "tool" and registry.get(r.tool or "") is None)
    ]
    has_runnable = any(
        r.kind == "tool" and registry.get(r.tool or "") is not None
        for r in requests
    )
    degradacion: str | None = None
    detalle = ""
    tool_audit = ""
    if degraded and not has_runnable:
        first = degraded[0]
        if first.kind == "tool":
            degradacion = "tool_inexistente"
            tool_audit = first.tool or ""
            detalle = f"Herramienta inexistente: {tool_audit}."
        else:
            degradacion = "unsupported"
            detalle = first.text

    # Recién con plan válido se registra el turno: turn cuenta solo turnos
    # usuario→modelo, alineado con len(turnos) y Event.turn. Las líneas de
    # comando no lo incrementan; sesiones viejas no se reescriben.
    session.turn = len(session.turnos) + 1
    session.messages.append({"role": "user", "content": user_text})
    session.log("user_message", text=user_text)
    session.log("selector_response", content=raw[:2000])
    session.log(
        "plan", requests=[request.to_dict() for request in requests]
    )
    if degradacion:
        session.log("degraded_plan", motivo=degradacion, detalle=detalle)
        emit(view, f"  [DEGRADADO] {degradacion}: {detalle}", "degraded")
        if store is not None:
            store.log_execution(
                session.id, time.time(), tool_audit, {}, detalle, "degradado"
            )

    turno = Turno(peticion=user_text, degradacion=degradacion)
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
        accion = run_tool(
            session,
            registry,
            gate,
            request.tool or "",
            request.arguments,
            store=store,
            view=view,
        )
        turno.acciones.append(accion)
        outcome = {
            "request": request.text,
            "kind": "tool",
            "tool": request.tool,
            "arguments": request.arguments,
            "estado": accion.estado,
        }
        if accion.estado == "ok":
            outcome["resultado"] = accion.resultado
        else:
            outcome["error"] = accion.error
        outcomes.append(outcome)

    if len(outcomes) == 1 and outcomes[0]["kind"] == "unsupported":
        final = f"{UNSUPPORTED_PREFIX}{outcomes[0]['request']}"
    else:
        payload = {"peticion": user_text, "resultados": outcomes}
        humanizer_messages = [
            {"role": "system", "content": HUMANIZER_PROMPT},
            {
                "role": "user",
                "content": json.dumps(payload, ensure_ascii=False),
            },
        ]
        final = _model_call(
            session, client, humanizer_messages, store=store,
            view=view, waiting="Redactando",
        ).strip()
        final = final or "(sin respuesta)"
        session.log("humanizer_message", content=final)

    turno.resultado = final
    session.turnos.append(turno)
    session.messages.append({"role": "assistant", "content": final})
    session.log("assistant_message", content=final)
    return final
