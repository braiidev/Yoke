import json
import tempfile
import unittest
from pathlib import Path

from yoke.db import Store
from yoke.gate import DEFAULT_PREAPPROVED, ScriptedGate
from yoke.loop import (
    YokeError,
    parse_plan,
    run_tool,
    run_turn,
    selector_prompt,
)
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
        self.registry = Registry(Store(self.root / "yoke.db"))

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
            DEFAULT_PREAPPROVED,
        )
        self.assertEqual(answer, "El archivo dice hola y mundo.")
        self.assertEqual(len(gate.seen), 1)
        self.assertEqual(gate.seen[0].tool, "read")
        self.assertEqual(len(client.calls), 2)
        self.assertIn("selector", client.calls[0][0]["content"].lower())
        self.assertIn("humanizador", client.calls[1][0]["content"].lower())
        payload = json.loads(client.calls[1][1]["content"])
        self.assertEqual(payload["outcomes"][0]["kind"], "tool")
        self.assertIn("hola", payload["outcomes"][0]["result"])
        self.assertTrue(any(e.type == "execution" for e in self.session.events))
        self.assertEqual(
            self.session.messages[-1]["content"],
            "El archivo dice hola y mundo.",
        )

    def test_rejection_is_returned_to_humanizer(self) -> None:
        client = FakeClient(
            plan(tool_req("leé a.txt", "read", path="a.txt")),
            "No se ejecutó porque fue rechazado.",
        )
        gate = ScriptedGate([False])
        answer = run_turn(
            self.session,
            self.registry,
            gate,
            client,
            "Leé a.txt",
            DEFAULT_PREAPPROVED,
        )
        self.assertIn("rechazado", answer.lower())
        payload = json.loads(client.calls[1][1]["content"])
        self.assertIn("Rechazado", payload["outcomes"][0]["result"])
        self.assertTrue(any(e.type == "rejection" for e in self.session.events))
        self.assertFalse(any(e.type == "execution" for e in self.session.events))

    def test_chat_goes_to_humanizer_without_tools(self) -> None:
        client = FakeClient(
            plan({"text": "hablemos de algo", "kind": "chat"}),
            "Claro, hablemos.",
        )
        gate = ScriptedGate([])
        answer = run_turn(
            self.session,
            self.registry,
            gate,
            client,
            "hablemos de algo",
            DEFAULT_PREAPPROVED,
        )
        self.assertEqual(answer, "Claro, hablemos.")
        self.assertEqual(len(gate.seen), 0)
        self.assertEqual(len(client.calls), 2)
        payload = json.loads(client.calls[1][1]["content"])
        self.assertEqual(payload["outcomes"][0]["kind"], "chat")
        self.assertFalse(any(e.type == "execution" for e in self.session.events))

    def test_unsupported_single_answers_from_yoke(self) -> None:
        client = FakeClient(
            plan({"text": "dime el clima en mi ciudad", "kind": "unsupported"})
        )
        gate = ScriptedGate([])
        answer = run_turn(
            self.session,
            self.registry,
            gate,
            client,
            "dime el clima en mi ciudad",
            DEFAULT_PREAPPROVED,
        )
        self.assertEqual(
            answer, "No se pudo manejar la petición: dime el clima en mi ciudad"
        )
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(gate.seen), 0)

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
            self.session,
            self.registry,
            gate,
            client,
            "Leé a.txt y buscá mundo",
            DEFAULT_PREAPPROVED,
        )
        self.assertEqual(answer, "Leí a.txt y encontré mundo.")
        self.assertEqual([p.tool for p in gate.seen], ["read", "search"])
        self.assertEqual(len(client.calls), 2)
        payload = json.loads(client.calls[1][1]["content"])
        self.assertEqual(
            [o["tool"] for o in payload["outcomes"]], ["read", "search"]
        )
        self.assertIn("hola", payload["outcomes"][0]["result"])
        self.assertIn("a.txt:2", payload["outcomes"][1]["result"])

    def test_more_than_three_requests_rejected_without_execution(self) -> None:
        requests = [
            {"text": f"petición {i}", "kind": "chat"} for i in range(4)
        ]
        client = FakeClient(plan(*requests))
        gate = ScriptedGate([])
        with self.assertRaises(YokeError) as ctx:
            run_turn(
                self.session,
                self.registry,
                gate,
                client,
                "cuatro cosas",
                DEFAULT_PREAPPROVED,
            )
        self.assertIn("Máximo 3", str(ctx.exception))
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(gate.seen), 0)

    def test_automatic_preapproved_read_runs_without_gate(self) -> None:
        self.session.mode = "automatic"
        client = FakeClient(
            plan(tool_req("leé a.txt", "read", path="a.txt")),
            "ok",
        )
        gate = ScriptedGate([])
        run_turn(
            self.session,
            self.registry,
            gate,
            client,
            "Leé a.txt",
            DEFAULT_PREAPPROVED,
        )
        self.assertEqual(len(gate.seen), 0)
        self.assertTrue(any(e.type == "execution" for e in self.session.events))

    def test_automatic_write_still_asks(self) -> None:
        self.session.mode = "automatic"
        client = FakeClient(
            plan(tool_req("escribí b.txt", "write", path="b.txt", content="x")),
            "No se escribió.",
        )
        gate = ScriptedGate([False])
        run_turn(
            self.session,
            self.registry,
            gate,
            client,
            "Escribí b.txt",
            DEFAULT_PREAPPROVED,
        )
        self.assertEqual(len(gate.seen), 1)
        self.assertFalse((self.root / "b.txt").exists())

    def test_selector_unknown_tool_is_unsupported(self) -> None:
        client = FakeClient(plan(tool_req("usá git", "git")))
        gate = ScriptedGate([])
        answer = run_turn(
            self.session,
            self.registry,
            gate,
            client,
            "usá git",
            DEFAULT_PREAPPROVED,
        )
        self.assertEqual(answer, "No se pudo manejar la petición: usá git")
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(gate.seen), 0)

    def test_run_tool_unknown(self) -> None:
        output = run_tool(
            self.session,
            self.registry,
            ScriptedGate([]),
            "git",
            {},
            DEFAULT_PREAPPROVED,
        )
        self.assertIn("inexistente", output)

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


if __name__ == "__main__":
    unittest.main()
