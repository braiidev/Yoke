import io
import json
import unittest
from contextlib import redirect_stdout
from unittest import mock

from repl_operador import cli
from repl_operador.operators import OpenAIClient


def _response(content: str = '{"ok":true}') -> mock.MagicMock:
    body = json.dumps(
        {"choices": [{"message": {"content": content}}]}
    ).encode("utf-8")
    response = mock.MagicMock()
    response.read.return_value = body
    response.__enter__.return_value = response
    response.__exit__.return_value = False
    return response


class OpenAIClientTest(unittest.TestCase):
    def _payload(self, **kwargs) -> dict:
        client = OpenAIClient(
            "https://api.example/v1", "key", "model", **kwargs
        )
        captured = {}

        def fake_urlopen(request, timeout):
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            captured["headers"] = dict(request.header_items())
            return _response()

        with mock.patch(
            "urllib.request.urlopen", side_effect=fake_urlopen
        ):
            client.chat([{"role": "user", "content": "hola"}])
        return captured

    def test_reasoning_effort_omitted_by_default(self) -> None:
        captured = self._payload()
        self.assertNotIn("reasoning_effort", captured["payload"])

    def test_reasoning_effort_sent_when_set(self) -> None:
        captured = self._payload(reasoning_effort="low")
        self.assertEqual(captured["payload"]["reasoning_effort"], "low")
        self.assertEqual(
            captured["headers"].get("User-agent"),
            f"repl-operador/{cli.__version__}",
        )

    def test_client_from_env_reads_reasoning_effort(self) -> None:
        env = {
            "REPL_OPERADOR_API_KEY": "key",
            "REPL_OPERADOR_MODEL": "model",
            "REPL_OPERADOR_REASONING_EFFORT": " low ",
        }
        session = mock.MagicMock()
        with mock.patch.dict("os.environ", env, clear=True):
            client = cli._client_from_env(session)
        self.assertEqual(client.reasoning_effort, "low")

    def test_client_from_env_without_reasoning_effort(self) -> None:
        env = {
            "REPL_OPERADOR_API_KEY": "key",
            "REPL_OPERADOR_MODEL": "model",
        }
        session = mock.MagicMock()
        with redirect_stdout(io.StringIO()):
            with mock.patch.dict("os.environ", env, clear=True):
                client = cli._client_from_env(session)
        self.assertIsNone(client.reasoning_effort)


if __name__ == "__main__":
    unittest.main()
