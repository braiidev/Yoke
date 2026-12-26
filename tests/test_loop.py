import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yoke.db import Store
from yoke.gate import ScriptedGate
from yoke.loop import (
    PlanError,
    YokeError,
    parse_plan,
    run_tool,
    run_turn,
    selector_prompt,
    selector_user_message,
    validate_plan,
)
from yoke.operators import ModelError, TransientModelError
from yoke.registry import Registry
from yoke.session import Session


class FakeClient:
    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls: list[list[dict]] = []

    def chat(self, messages: list[dict]) -> str:
        self.calls.append(messages)
        if not self.replies:
            raise AssertionError("llamada extra al modelo")
        return self.replies.pop(0)


class ScriptedClient:
    """Devuelve respuestas o lanza errores guionados en orden."""

    def __init__(self, *outcomes: object) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[list[dict]] = []

    def chat(self, messages: list[dict]) -> str:
        self.calls.append(messages)
        if not self.outcomes:
            raise AssertionError("llamada extra al modelo")
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return str(outcome)


class RecordingView:
    """Vista mínima para comprobar las etapas de espera emitidas por loop."""

    def __init__(self) -> None:
        self.waiting_calls: list[str | None] = []
        self.live_lines: list[tuple[str, str]] = []

    def waiting(self, text: str | None = None) -> None:
        self.waiting_calls.append(text)

    def live(self, text: str = "", style: str = "") -> None:
        self.live_lines.append((text, style))


def plan(*requests: dict) -> str:
    return json.dumps({"requests": list(requests)}, ensure_ascii=False)


def tool_req(text: str, name: str, **args) -> dict:
    return {"text": text, "kind": "tool", "tool": name, "arguments": args}


class YokeLoopTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "a.txt").write_text("hola\nmundo\n", encoding="utf-8")
        self.session = Session.new(str(self.root), mode="manual")
        self.store = Store(self.root / "yoke.db")
        self.registry = Registry(self.store)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_tool_flow_runs_gate_and_humanizer(self) -> None:
        client = FakeClient(
            plan(tool_req("leé a.txt", "read", path="a.txt")),
            "El archivo dice hola y mundo.",
        )
        gate = ScriptedGate([True])
        answer = run_turn(
            self.session,
            self.registry,
            gate,
            client,
            "Leé a.txt",
            store=self.store,
        )
        self.assertEqual(answer, "El archivo dice hola y mundo.")
        self.assertEqual(len(gate.seen), 1)
        self.assertEqual(gate.seen[0].tool, "read")
        self.assertEqual(len(client.calls), 2)
        # Selector: stateless, un solo mensaje user, sin identidad
        self.assertEqual(len(client.calls[0]), 1)
        self.assertEqual(client.calls[0][0]["role"], "user")
        selector_msg = client.calls[0][0]["content"]
        self.assertNotIn("Sos el selector", selector_msg)
        self.assertIn("Herramientas registradas", selector_msg)
        self.assertIn('"peticion": "Leé a.txt"', selector_msg)
        # Humanizador: system + user, regla no inventes solo acá
        self.assertIn("no inventes", client.calls[1][0]["content"].lower())
        self.assertIn("preferí decir que no sabés", client.calls[1][0]["content"].lower())
        payload = json.loads(client.calls[1][1]["content"])
        self.assertEqual(payload["peticion"], "Leé a.txt")
        self.assertEqual(payload["resultados"][0]["kind"], "tool")
        self.assertIn("hola", payload["resultados"][0]["resultado"])
        self.assertTrue(any(e.type == "execution" for e in self.session.events))
        self.assertEqual(self.session.messages[-1]["content"], "El archivo dice hola y mundo.")
        # Turno guardado
        self.assertEqual(len(self.session.turnos), 1)
        turno = self.session.turnos[0]
        self.assertEqual(turno.peticion, "Leé a.txt")
        self.assertEqual(len(turno.acciones), 1)
        self.assertEqual(turno.acciones[0].tool, "read")
        self.assertEqual(turno.acciones[0].estado, "ok")
        self.assertIn("hola", turno.acciones[0].resultado or "")

    def test_selector_is_stateless_no_session_messages(self) -> None:
        # simula historial previo que NO debe llegar al selector
        self.session.messages.append({"role": "user", "content": "secreto viejo"})
        self.session.messages.append({"role": "assistant", "content": "respuesta vieja"})
        client = FakeClient(
            plan({"text": "hola", "kind": "chat"}),
            "Hola.",
        )
        gate = ScriptedGate([])
        run_turn(self.session, self.registry, gate, client, "hola", store=self.store)
        selector_msg = client.calls[0][0]["content"]
        self.assertNotIn("secreto viejo", selector_msg)
        self.assertNotIn("respuesta vieja", selector_msg)
        # pero sí queda en respaldo
        self.assertTrue(any(m["content"] == "secreto viejo" for m in self.session.messages))

    def test_selector_receives_previous_turn_only(self) -> None:
        # turno 1
        client1 = FakeClient(plan({"text": "primero", "kind": "chat"}), "r1")
        run_turn(self.session, self.registry, ScriptedGate([]), client1, "primero", store=self.store)
        # turno 2
        client2 = FakeClient(plan({"text": "segundo", "kind": "chat"}), "r2")
        run_turn(self.session, self.registry, ScriptedGate([]), client2, "segundo", store=self.store)
        # turno 3: debe ver turno 2 completo, no turno 1 ni session.messages
        client3 = FakeClient(plan({"text": "tercero", "kind": "chat"}), "r3")
        run_turn(self.session, self.registry, ScriptedGate([]), client3, "tercero", store=self.store)
        selector_msg = client3.calls[0][0]["content"]
        self.assertIn('"peticion": "segundo"', selector_msg)
        self.assertIn('"resultado": "r2"', selector_msg)
        self.assertNotIn('"peticion": "primero"', selector_msg)
        # no arrastra historial completo
        self.assertEqual(len(client3.calls[0]), 1)

    def test_rejection_is_returned_to_humanizer(self) -> None:
        client = FakeClient(
            plan(tool_req("leé a.txt", "read", path="a.txt")),
            "No se ejecutó porque fue rechazado.",
        )
        gate = ScriptedGate([False])
        answer = run_turn(
            self.session, self.registry, gate, client, "Leé a.txt", store=self.store
        )
        self.assertIn("rechazado", answer.lower())
        payload = json.loads(client.calls[1][1]["content"])
        self.assertEqual(payload["resultados"][0]["estado"], "rechazado")
        self.assertIn("Rechazado", payload["resultados"][0]["error"])
        self.assertTrue(any(e.type == "rejection" for e in self.session.events))
        self.assertFalse(any(e.type == "execution" for e in self.session.events))
        turno = self.session.turnos[0]
        self.assertEqual(turno.acciones[0].estado, "rechazado")

    def test_chat_goes_to_humanizer_without_tools(self) -> None:
        client = FakeClient(
            plan({"text": "hablemos de algo", "kind": "chat"}),
            "Claro, hablemos.",
        )
        gate = ScriptedGate([])
        answer = run_turn(
            self.session, self.registry, gate, client, "hablemos de algo", store=self.store
        )
        self.assertEqual(answer, "Claro, hablemos.")
        self.assertEqual(len(gate.seen), 0)
        self.assertEqual(len(client.calls), 2)
        payload = json.loads(client.calls[1][1]["content"])
        self.assertEqual(payload["resultados"][0]["kind"], "chat")
        self.assertFalse(any(e.type == "execution" for e in self.session.events))
        self.assertEqual(self.session.turnos[0].acciones, [])

    def test_unsupported_single_answers_from_yoke(self) -> None:
        client = FakeClient(
            plan({"text": "dime el clima en mi ciudad", "kind": "unsupported"})
        )
        gate = ScriptedGate([])
        answer = run_turn(
            self.session, self.registry, gate, client, "dime el clima en mi ciudad", store=self.store
        )
        self.assertEqual(answer, "No se pudo manejar la petición: dime el clima en mi ciudad")
        self.assertEqual(len(client.calls), 1)  # sin humanizador
        self.assertEqual(len(gate.seen), 0)
        self.assertEqual(self.session.turnos[0].acciones, [])
        self.assertEqual(self.session.turnos[0].resultado, answer)

    def test_multi_runs_in_written_order_and_humanizes_once(self) -> None:
        client = FakeClient(
            plan(
                tool_req("leé a.txt", "read", path="a.txt"),
                tool_req("buscá mundo", "search", query="mundo"),
            ),
            "Leí a.txt y encontré mundo.",
        )
        gate = ScriptedGate([True, True])
        answer = run_turn(
            self.session, self.registry, gate, client, "Leé a.txt y buscá mundo", store=self.store
        )
        self.assertEqual(answer, "Leí a.txt y encontré mundo.")
        self.assertEqual([p.tool for p in gate.seen], ["read", "search"])
        self.assertEqual(len(client.calls), 2)
        payload = json.loads(client.calls[1][1]["content"])
        self.assertEqual([o["tool"] for o in payload["resultados"]], ["read", "search"])
        self.assertIn("hola", payload["resultados"][0]["resultado"])
        self.assertIn("a.txt:2", payload["resultados"][1]["resultado"])
        turno = self.session.turnos[0]
        self.assertEqual([a.tool for a in turno.acciones], ["read", "search"])

    def test_more_than_three_requests_rejected_without_execution(self) -> None:
        requests = [{"text": f"petición {i}", "kind": "chat"} for i in range(4)]
        client = FakeClient(plan(*requests))
        gate = ScriptedGate([])
        with self.assertRaises(YokeError) as ctx:
            run_turn(self.session, self.registry, gate, client, "cuatro cosas", store=self.store)
        self.assertIn("Máximo 3", str(ctx.exception))
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(gate.seen), 0)
        self.assertEqual(self.session.turnos, [])

    def test_automatic_preapproved_read_runs_without_gate(self) -> None:
        self.session.mode = "automatic"
        client = FakeClient(plan(tool_req("leé a.txt", "read", path="a.txt")), "ok")
        gate = ScriptedGate([])
        run_turn(self.session, self.registry, gate, client, "Leé a.txt", store=self.store)
        self.assertEqual(len(gate.seen), 0)
        self.assertTrue(any(e.type == "execution" for e in self.session.events))

    def test_automatic_write_preapproved_by_risk(self) -> None:
        # v2: automatic preaprueba READ y WRITE; bash(exec) sigue manual
        self.session.mode = "automatic"
        client = FakeClient(
            plan(tool_req("escribí b.txt", "write", path="b.txt", content="x")),
            "Escrito.",
        )
        gate = ScriptedGate([])
        run_turn(self.session, self.registry, gate, client, "Escribí b.txt", store=self.store)
        self.assertEqual(len(gate.seen), 0)
        self.assertTrue((self.root / "b.txt").exists())

    def test_selector_unknown_tool_is_unsupported(self) -> None:
        client = FakeClient(plan(tool_req("usá git", "git")))
        gate = ScriptedGate([])
        answer = run_turn(self.session, self.registry, gate, client, "usá git", store=self.store)
        self.assertEqual(answer, "No se pudo manejar la petición: usá git")
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(gate.seen), 0)

    def test_run_tool_unknown_returns_accion(self) -> None:
        accion = run_tool(self.session, self.registry, ScriptedGate([]), "git", {}, store=self.store)
        self.assertEqual(accion.estado, "error")
        self.assertIn("inexistente", accion.error or "")

    def test_automatic_bash_asks_but_can_be_always(self) -> None:
        self.session.mode = "automatic"
        client = FakeClient(
            plan(tool_req("corré echo", "bash", command="echo hola")),
            "ok",
        )
        gate = ScriptedGate(["always"])
        run_turn(self.session, self.registry, gate, client, "corré echo", store=self.store)
        self.assertEqual(len(gate.seen), 1)
        # segunda vez mismo comando: no pregunta
        client2 = FakeClient(
            plan(tool_req("corré echo", "bash", command="echo hola")),
            "ok2",
        )
        gate2 = ScriptedGate([])
        run_turn(self.session, self.registry, gate2, client2, "corré echo", store=self.store)
        self.assertEqual(len(gate2.seen), 0)
        # comando distinto: vuelve a preguntar
        client3 = FakeClient(
            plan(tool_req("corré otra", "bash", command="echo otra")),
            "ok3",
        )
        gate3 = ScriptedGate(["once"])
        run_turn(self.session, self.registry, gate3, client3, "corré otra", store=self.store)
        self.assertEqual(len(gate3.seen), 1)
        # once no guardó: mismo comando vuelve a preguntar
        client4 = FakeClient(
            plan(tool_req("corré otra", "bash", command="echo otra")),
            "ok4",
        )
        gate4 = ScriptedGate(["cancel"])
        answer = run_turn(self.session, self.registry, gate4, client4, "corré otra", store=self.store)
        self.assertEqual(len(gate4.seen), 1)
        self.assertEqual(self.session.turnos[-1].acciones[-1].estado, "rechazado")

    def test_execution_log_records_actions(self) -> None:
        client = FakeClient(plan(tool_req("leé a.txt", "read", path="a.txt")), "ok")
        run_turn(self.session, self.registry, ScriptedGate([True]), client, "Leé a.txt", store=self.store)
        rows = self.store.executions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["tool"], "read")
        self.assertEqual(rows[0]["estado"], "ok")
        self.assertEqual(rows[0]["session_id"], self.session.id)
        self.assertEqual(rows[0]["arguments"], {"path": "a.txt"})

    def test_execution_log_records_rejected_and_error(self) -> None:
        # rechazado
        client = FakeClient(plan(tool_req("leé a.txt", "read", path="a.txt")), "no")
        run_turn(self.session, self.registry, ScriptedGate([False]), client, "Leé a.txt", store=self.store)
        # error (archivo inexistente, preaprobado en automatic para no pasar por gate)
        self.session.mode = "automatic"
        client2 = FakeClient(plan(tool_req("leé nope", "read", path="nope.txt")), "falló")
        run_turn(self.session, self.registry, ScriptedGate([]), client2, "Leé nope", store=self.store)
        rows = self.store.executions()
        estados = [r["estado"] for r in rows]  # DESC
        self.assertIn("rechazado", estados)
        self.assertIn("error", estados)

    def test_parse_plan_accepts_fenced_json(self) -> None:
        content = '```json\n{"requests":[{"text":"hola","kind":"chat"}]}\n```'
        requests = parse_plan(content)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].kind, "chat")

    def test_selector_prompt_forbids_native_tool_call_format(self) -> None:
        prompt = selector_prompt(self.registry)
        self.assertIn("no uses el formato", prompt.lower())
        self.assertIn('{"name":...', prompt)
        self.assertIn('{"requests":[...]}', prompt)
        self.assertNotIn("Sos el selector de Yoke", prompt)

    def test_selector_user_message_contains_catalog_and_previous_turn(self) -> None:
        from yoke.models import Turno, Accion

        prev = Turno(
            peticion="hola",
            acciones=[Accion(tool="read", arguments={"path": "a.txt"}, resultado="ok", estado="ok")],
            resultado="listo",
        )
        msg = selector_user_message(self.registry, prev, "qué sigue")
        self.assertIn('"catalogo"', msg)
        self.assertIn('"read"', msg)
        self.assertIn('"turno_anterior"', msg)
        self.assertIn('"peticion": "hola"', msg)
        self.assertIn('"peticion": "qué sigue"', msg)
        # catálogo completo (6 tools)
        for name in ["read", "write", "edit", "search", "list", "bash"]:
            self.assertIn(name, msg)

    def test_humanizer_prompt_has_no_invention_rule_only(self) -> None:
        from yoke.loop import HUMANIZER_PROMPT

        self.assertIn("no inventes", HUMANIZER_PROMPT.lower())
        self.assertIn("preferí decir que no sabés", HUMANIZER_PROMPT.lower())
        self.assertNotIn("Sos el Humanizador de Yoke", HUMANIZER_PROMPT)

    def test_bash_risk_change_in_sqlite_governs_approval(self) -> None:
        # sin excepción dura: si bash pasa a READ, automático no pregunta
        self.session.mode = "automatic"
        with self.store._connection() as conn:
            conn.execute("UPDATE tools SET risk='read' WHERE nombre='bash'")
        # refrescar registry leyendo store (Registry no cachea)
        client = FakeClient(
            plan(tool_req("corré echo", "bash", command="echo hola")),
            "ok",
        )
        gate = ScriptedGate([])
        run_turn(self.session, self.registry, gate, client, "corré echo", store=self.store)
        self.assertEqual(len(gate.seen), 0)

    def test_run_prints_run_before_execution_even_preapproved(self) -> None:
        import io, contextlib
        self.session.mode = "automatic"
        client = FakeClient(plan(tool_req("leé a.txt", "read", path="a.txt")), "ok")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            run_turn(self.session, self.registry, ScriptedGate([]), client, "Leé a.txt", store=self.store)
        out = buf.getvalue()
        self.assertIn("[RUN] read: a.txt", out)
        self.assertIn("[OK]", out)

    def test_bash_nonzero_is_error_for_view_log_and_humanizer(self) -> None:
        import contextlib, io

        client = FakeClient(
            plan(tool_req("corré monitor", "bash", command="printf 'not found' >&2; exit 127")),
            "Falló con código 127.",
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            answer = run_turn(
                self.session,
                self.registry,
                ScriptedGate(["once"]),
                client,
                "corré monitor",
                store=self.store,
            )
        self.assertEqual(answer, "Falló con código 127.")
        accion = self.session.turnos[0].acciones[0]
        self.assertEqual(accion.estado, "error")
        self.assertIn("código: 127", accion.error or "")
        self.assertIn("not found", accion.error or "")
        self.assertIn("[ERROR] código: 127", buf.getvalue())
        self.assertNotIn("[OK]", buf.getvalue())
        rows = self.store.executions()
        self.assertEqual(rows[0]["estado"], "error")
        self.assertIn("código: 127", rows[0]["resultado_o_error"])
        payload = json.loads(client.calls[1][1]["content"])
        self.assertEqual(payload["resultados"][0]["estado"], "error")
        self.assertIn("código: 127", payload["resultados"][0]["error"])

    def test_turn_counts_only_model_turns(self) -> None:
        client = FakeClient(
            plan({"text": "primero", "kind": "chat"}), "r1",
            plan({"text": "segundo", "kind": "chat"}), "r2",
        )
        run_turn(self.session, self.registry, ScriptedGate([]), client, "primero", store=self.store)
        run_turn(self.session, self.registry, ScriptedGate([]), client, "segundo", store=self.store)
        self.assertEqual(self.session.turn, 2)
        self.assertEqual(len(self.session.turnos), 2)
        self.assertEqual(
            [e.turn for e in self.session.events if e.type == "user_message"],
            [1, 2],
        )

    def test_validate_plan_checks_arguments_against_manifest(self) -> None:
        cases = [
            (tool_req("leé", "read"), "faltan argumentos obligatorios"),
            (tool_req("leé", "read", path="a.txt", extra=1), "argumentos no declarados"),
            (tool_req("leé", "read", path=123), "se esperaba tipo string"),
            (tool_req("leé", "read", path="a.txt", limit=0), "menor que 1"),
            (tool_req("leé", "read", path="a.txt", limit=9999), "mayor que 5000"),
            (tool_req("leé", "read", path="a.txt", offset=True), "se esperaba tipo integer"),
        ]
        for request, expected in cases:
            with self.subTest(request=request):
                with self.assertRaises(PlanError) as ctx:
                    validate_plan(parse_plan(plan(request)), self.registry)
                self.assertIn(expected, str(ctx.exception))
        # chat, unsupported y tool inexistente (atajo unsupported) no se rechazan
        validate_plan(
            parse_plan(
                plan(
                    {"text": "hola", "kind": "chat"},
                    {"text": "no sé", "kind": "unsupported"},
                    tool_req("usá git", "git"),
                )
            ),
            self.registry,
        )
        validate_plan(
            parse_plan(plan(tool_req("leé", "read", path="a.txt", limit=10))),
            self.registry,
        )

    def test_invalid_plan_does_not_persist_user_message(self) -> None:
        client = FakeClient(plan(tool_req("leé a.txt", "read", path=123)))
        gate = ScriptedGate([])
        with self.assertRaises(YokeError) as ctx:
            run_turn(self.session, self.registry, gate, client, "leé a.txt", store=self.store)
        self.assertIn("se esperaba tipo string", str(ctx.exception))
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(gate.seen), 0)
        self.assertEqual(self.session.turn, 0)
        self.assertEqual(self.session.turnos, [])
        self.assertEqual(self.session.messages, [])
        self.assertEqual(self.session.events, [])
        self.assertEqual(self.store.executions(), [])
        # Un intento posterior válido queda en turn 1, sin rastro del fallo
        client2 = FakeClient(plan({"text": "hola", "kind": "chat"}), "Hola.")
        run_turn(self.session, self.registry, gate, client2, "hola", store=self.store)
        self.assertEqual(self.session.turn, 1)
        self.assertEqual([e.turn for e in self.session.events if e.type == "user_message"], [1])

    def test_unsupported_turn_is_marked_logged_and_shown(self) -> None:
        import contextlib, io

        client = FakeClient(plan({"text": "dime el clima", "kind": "unsupported"}))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            answer = run_turn(
                self.session, self.registry, ScriptedGate([]), client,
                "dime el clima", store=self.store,
            )
        self.assertEqual(answer, "No se pudo manejar la petición: dime el clima")
        self.assertEqual(len(client.calls), 1)  # sin Humanizador
        self.assertEqual(self.session.turnos[0].degradacion, "unsupported")
        events = [e for e in self.session.events if e.type == "degraded_plan"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].payload["motivo"], "unsupported")
        self.assertIn("[DEGRADADO] unsupported: dime el clima", buf.getvalue())
        rows = self.store.executions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["estado"], "degradado")
        self.assertEqual(rows[0]["tool"], "")
        self.assertEqual(rows[0]["resultado_o_error"], "dime el clima")

    def test_unknown_tool_turn_is_marked_as_tool_inexistente(self) -> None:
        import contextlib, io

        client = FakeClient(plan(tool_req("usá git", "git")))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            answer = run_turn(
                self.session, self.registry, ScriptedGate([]), client,
                "usá git", store=self.store,
            )
        self.assertEqual(answer, "No se pudo manejar la petición: usá git")
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(self.session.turnos[0].degradacion, "tool_inexistente")
        events = [e for e in self.session.events if e.type == "degraded_plan"]
        self.assertEqual(events[0].payload["motivo"], "tool_inexistente")
        self.assertIn("[DEGRADADO] tool_inexistente: Herramienta inexistente: git", buf.getvalue())
        rows = self.store.executions()
        self.assertEqual(rows[0]["estado"], "degradado")
        self.assertEqual(rows[0]["tool"], "git")

    def test_invalid_plan_shows_degraded_notice_without_persisting(self) -> None:
        import contextlib, io
        from yoke.loop import InvalidPlanError

        client = FakeClient(plan(tool_req("leé", "read", path=123)))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with self.assertRaises(InvalidPlanError):
                run_turn(
                    self.session, self.registry, ScriptedGate([]), client,
                    "leé", store=self.store,
                )
        self.assertIn("[DEGRADADO] plan inválido: read.path: se esperaba tipo string", buf.getvalue())
        self.assertEqual(self.session.turn, 0)
        self.assertEqual(self.session.events, [])
        self.assertEqual(self.store.executions(), [])

    def test_old_turn_without_degradacion_loads(self) -> None:
        from yoke.models import Turno

        old = {"peticion": "hola", "acciones": [], "resultado": "No hice nada."}
        turno = Turno.from_dict(old)
        self.assertIsNone(turno.degradacion)
        self.assertEqual(turno.to_dict(), old)

    def test_format_action(self) -> None:
        from yoke.loop import format_action
        self.assertEqual(format_action("read", {"path": "README.md"}), "read: README.md")
        self.assertEqual(format_action("search", {"query": "Yoke", "path": "README.md"}), 'search: "Yoke" en README.md')
        self.assertEqual(format_action("bash", {"command": "echo hi"}), "bash: echo hi")
        self.assertEqual(format_action("list", {"path": "."}), "list: .")

    def test_transient_error_retries_selector_with_backoff_and_succeeds(self) -> None:
        chat_plan = plan({"text": "hola", "kind": "chat"})
        client = ScriptedClient(
            TransientModelError("HTTP 503"), chat_plan, "Hola."
        )
        with mock.patch("yoke.loop.time.sleep") as sleep:
            answer = run_turn(
                self.session, self.registry, ScriptedGate([]), client,
                "hola", store=self.store,
            )
        self.assertEqual(answer, "Hola.")
        self.assertEqual(sleep.call_args_list, [mock.call(2.0)])
        self.assertEqual(len(client.calls), 3)
        self.assertEqual(self.session.turn, 1)
        self.assertFalse([e for e in self.session.events if e.type == "error"])

    def test_transient_error_retries_humanizer_with_backoff_and_succeeds(self) -> None:
        client = ScriptedClient(
            plan({"text": "hola", "kind": "chat"}),
            TransientModelError("timeout"),
            TransientModelError("timeout"),
            "Hola.",
        )
        with mock.patch("yoke.loop.time.sleep") as sleep:
            answer = run_turn(
                self.session, self.registry, ScriptedGate([]), client,
                "hola", store=self.store,
            )
        self.assertEqual(answer, "Hola.")
        self.assertEqual(
            sleep.call_args_list, [mock.call(2.0), mock.call(4.0)]
        )
        self.assertEqual(len(client.calls), 4)
        self.assertEqual(self.session.turn, 1)

    def test_transient_error_exhausts_four_attempts_then_logs_once(self) -> None:
        client = ScriptedClient(*([TransientModelError("HTTP 503")] * 4))
        with mock.patch("yoke.loop.time.sleep") as sleep:
            with self.assertRaises(YokeError) as ctx:
                run_turn(
                    self.session, self.registry, ScriptedGate([]), client,
                    "hola", store=self.store,
                )
        self.assertEqual(
            sleep.call_args_list,
            [mock.call(2.0), mock.call(4.0), mock.call(8.0)],
        )
        self.assertEqual(len(client.calls), 4)
        self.assertIn("HTTP 503", str(ctx.exception))
        self.assertIn("tras 4 intentos", str(ctx.exception))
        errors = [e for e in self.session.events if e.type == "error"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(self.session.turn, 0)
        self.assertEqual(self.session.turnos, [])
        self.assertEqual(self.session.messages, [])

    def test_retry_mode_manual_disables_automatic_retries(self) -> None:
        config = self.store.get_config()
        config.retry_mode = "manual"
        self.store.save_config(config)
        client = ScriptedClient(
            TransientModelError("HTTP 503"),
            plan({"text": "hola", "kind": "chat"}),
            "Hola.",
        )
        with mock.patch("yoke.loop.time.sleep") as sleep:
            with self.assertRaises(YokeError) as ctx:
                run_turn(
                    self.session, self.registry, ScriptedGate([]), client,
                    "hola", store=self.store,
                )
        sleep.assert_not_called()
        self.assertEqual(len(client.calls), 1)
        self.assertIn("HTTP 503", str(ctx.exception))
        self.assertNotIn("tras", str(ctx.exception))
        self.assertEqual(
            len([e for e in self.session.events if e.type == "error"]), 1
        )

    def test_non_transient_error_is_not_retried(self) -> None:
        client = ScriptedClient(
            ModelError("HTTP 401: no autorizado"),
            plan({"text": "hola", "kind": "chat"}),
            "Hola.",
        )
        with mock.patch("yoke.loop.time.sleep") as sleep:
            with self.assertRaises(YokeError) as ctx:
                run_turn(
                    self.session, self.registry, ScriptedGate([]), client,
                    "hola", store=self.store,
                )
        sleep.assert_not_called()
        self.assertEqual(len(client.calls), 1)
        self.assertIn("HTTP 401", str(ctx.exception))

    def test_waiting_stages_follow_selector_tool_and_humanizer(self) -> None:
        client = FakeClient(
            plan(tool_req("leé a.txt", "read", path="a.txt")),
            "El archivo dice hola y mundo.",
        )
        view = RecordingView()
        run_turn(
            self.session, self.registry, ScriptedGate([True]), client,
            "Leé a.txt", store=self.store, view=view,
        )
        self.assertEqual(
            view.waiting_calls,
            ["Pensando", None, "Trabajando", None, "Redactando", None],
        )
        for label in view.waiting_calls:
            if label is not None:
                self.assertNotIn("Selector", label)
                self.assertNotIn("Humanizador", label)
                self.assertNotIn("Ejecutando", label)

    def test_waiting_skips_tool_stage_when_rejected_or_tool_fails(self) -> None:
        client = FakeClient(
            plan(tool_req("leé a.txt", "read", path="a.txt")), "no"
        )
        view = RecordingView()
        run_turn(
            self.session, self.registry, ScriptedGate([False]), client,
            "Leé a.txt", store=self.store, view=view,
        )
        self.assertEqual(
            view.waiting_calls,
            ["Pensando", None, "Redactando", None],
        )

        self.session.mode = "automatic"
        client2 = FakeClient(
            plan(tool_req("leé nope", "read", path="nope.txt")), "falló"
        )
        view2 = RecordingView()
        run_turn(
            self.session, self.registry, ScriptedGate([]), client2,
            "Leé nope", store=self.store, view=view2,
        )
        self.assertEqual(
            view2.waiting_calls,
            ["Pensando", None, "Trabajando", None, "Redactando", None],
        )

    def test_waiting_retry_labels_and_clear_on_exhaustion(self) -> None:
        client = ScriptedClient(
            TransientModelError("timeout"),
            plan({"text": "hola", "kind": "chat"}),
            TransientModelError("timeout"),
            "Hola.",
        )
        view = RecordingView()
        with mock.patch("yoke.loop.time.sleep"):
            run_turn(
                self.session, self.registry, ScriptedGate([]), client,
                "hola", store=self.store, view=view,
            )
        self.assertEqual(
            view.waiting_calls,
            [
                "Pensando", "Reintentando 1/3", None,
                "Redactando", "Reintentando 1/3", None,
            ],
        )

        exhausted = ScriptedClient(*([TransientModelError("HTTP 503")] * 4))
        view2 = RecordingView()
        with mock.patch("yoke.loop.time.sleep"):
            with self.assertRaises(YokeError):
                run_turn(
                    self.session, self.registry, ScriptedGate([]), exhausted,
                    "hola", store=self.store, view=view2,
                )
        self.assertEqual(
            view2.waiting_calls,
            [
                "Pensando", "Reintentando 1/3", "Reintentando 2/3",
                "Reintentando 3/3", None,
            ],
        )

    def test_waiting_manual_mode_has_no_retry_label_and_clears_on_error(self) -> None:
        config = self.store.get_config()
        config.retry_mode = "manual"
        self.store.save_config(config)
        client = ScriptedClient(TransientModelError("HTTP 503"))
        view = RecordingView()
        with mock.patch("yoke.loop.time.sleep") as sleep:
            with self.assertRaises(YokeError):
                run_turn(
                    self.session, self.registry, ScriptedGate([]), client,
                    "hola", store=self.store, view=view,
                )
        sleep.assert_not_called()
        self.assertEqual(view.waiting_calls, ["Pensando", None])


if __name__ == "__main__":
    unittest.main()
