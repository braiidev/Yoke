import io
import json
import os
import tempfile
import urllib.error
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from yoke import cli
from yoke.db import DEFAULT_BASE_URL, Config, Store
from yoke.operators import ModelError, OpenAIClient, TransientModelError, fetch_models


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
            f"yoke/{cli.__version__}",
        )

    def _client(self, env: dict, config: Config | None = None):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / "yoke.db")
            if config is not None:
                store.save_config(config)
            session = mock.MagicMock()
            with redirect_stdout(io.StringIO()):
                with mock.patch.dict("os.environ", env, clear=True):
                    return cli._client_from_env(session, store)

    def test_client_from_env_reads_reasoning_effort(self) -> None:
        env = {
            "YOKE_API_KEY": "key",
            "YOKE_MODEL": "model",
            "YOKE_REASONING_EFFORT": " low ",
        }
        client = self._client(env)
        self.assertEqual(client.reasoning_effort, "low")

    def test_client_from_env_without_reasoning_effort(self) -> None:
        env = {
            "YOKE_API_KEY": "key",
            "YOKE_MODEL": "model",
        }
        client = self._client(env)
        self.assertIsNone(client.reasoning_effort)

    def test_client_falls_back_to_sqlite_config(self) -> None:
        config = Config(
            base_url="https://db.example/v1",
            api_key="db-key",
            model="db-model",
            reasoning_effort="medium",
        )
        client = self._client({}, config)
        self.assertEqual(client.base_url, "https://db.example/v1")
        self.assertEqual(client.api_key, "db-key")
        self.assertEqual(client.model, "db-model")
        self.assertEqual(client.reasoning_effort, "medium")

    def test_env_overrides_sqlite_config(self) -> None:
        config = Config(
            base_url="https://db.example/v1",
            api_key="db-key",
            model="db-model",
            reasoning_effort="medium",
        )
        client = self._client(
            {
                "YOKE_API_KEY": "env-key",
                "YOKE_MODEL": "env-model",
                "YOKE_BASE_URL": "https://env.example/v1",
                "YOKE_REASONING_EFFORT": "low",
            },
            config,
        )
        self.assertEqual(client.base_url, "https://env.example/v1")
        self.assertEqual(client.api_key, "env-key")
        self.assertEqual(client.model, "env-model")
        self.assertEqual(client.reasoning_effort, "low")

    def test_hardcoded_default_base_url(self) -> None:
        client = self._client({"YOKE_API_KEY": "key", "YOKE_MODEL": "model"})
        self.assertEqual(client.base_url, DEFAULT_BASE_URL)

    def test_client_none_without_config(self) -> None:
        self.assertIsNone(self._client({}))

    def test_fetch_models_reads_ids_and_auth_header(self) -> None:
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["method"] = request.get_method()
            captured["headers"] = dict(request.header_items())
            response = mock.MagicMock()
            response.read.return_value = json.dumps(
                {"data": [{"id": "m1"}, {"id": "m2"}, {"object": "model"}]}
            ).encode("utf-8")
            response.__enter__.return_value = response
            response.__exit__.return_value = False
            return response

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            ids = fetch_models("https://api.example/v1/", "secret")
        self.assertEqual(ids, ["m1", "m2"])
        self.assertEqual(captured["url"], "https://api.example/v1/models")
        self.assertEqual(captured["method"], "GET")
        self.assertEqual(captured["headers"].get("Authorization"), "Bearer secret")

    def test_fetch_models_raises_model_error(self) -> None:
        error = urllib.error.HTTPError(
            "https://api.example/v1/models",
            401,
            "Unauthorized",
            {},
            io.BytesIO(b"Unauthorized"),
        )
        try:
            with mock.patch("urllib.request.urlopen", side_effect=error):
                with self.assertRaises(ModelError):
                    fetch_models("https://api.example/v1", "bad")
        finally:
            error.close()


    def _http_error(self, code: int) -> urllib.error.HTTPError:
        return urllib.error.HTTPError(
            "https://api.example/v1/chat/completions",
            code,
            "error",
            {},
            io.BytesIO(b"error"),
        )

    def test_chat_marks_transient_http_and_network_errors(self) -> None:
        client = OpenAIClient("https://api.example/v1", "key", "model")
        for code in (429, 500, 502, 503, 504):
            with self.subTest(code=code):
                with mock.patch("urllib.request.urlopen", side_effect=self._http_error(code)):
                    with self.assertRaises(TransientModelError):
                        client.chat([{"role": "user", "content": "hola"}])
        for error in (
            urllib.error.URLError("sin red"),
            TimeoutError("timeout"),
            ConnectionResetError("reset"),
        ):
            with self.subTest(error=type(error).__name__):
                with mock.patch("urllib.request.urlopen", side_effect=error):
                    with self.assertRaises(TransientModelError):
                        client.chat([{"role": "user", "content": "hola"}])

    def test_chat_non_transient_errors_are_plain_model_error(self) -> None:
        client = OpenAIClient("https://api.example/v1", "key", "model")
        for code in (400, 401, 403, 404, 422):
            with self.subTest(code=code):
                with mock.patch("urllib.request.urlopen", side_effect=self._http_error(code)):
                    with self.assertRaises(ModelError) as ctx:
                        client.chat([{"role": "user", "content": "hola"}])
                self.assertNotIsInstance(ctx.exception, TransientModelError)
        bad_json = mock.MagicMock()
        bad_json.read.return_value = b"no es json"
        bad_json.__enter__.return_value = bad_json
        bad_json.__exit__.return_value = False
        with mock.patch("urllib.request.urlopen", return_value=bad_json):
            with self.assertRaises(ModelError) as ctx:
                client.chat([{"role": "user", "content": "hola"}])
        self.assertNotIsInstance(ctx.exception, TransientModelError)

    def test_connection_timeout_precedence_and_config_preservation(self) -> None:
        from yoke.connection import connection_from_env
        from yoke.session import Session

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "yoke.db")
            config = store.get_config()
            config.request_timeout = 17.0
            config.theme = "dusk"
            config.show_commands_in_z1 = True
            store.save_config(config)
            session = Session.new(tmp)
            self._assert_timeout_precedence(store, session)

    def _assert_timeout_precedence(self, store, session) -> None:
        from yoke.connection import connection_from_env

        with mock.patch.dict("os.environ", {}, clear=False):
            os.environ.pop("YOKE_TIMEOUT", None)
            conn = connection_from_env(store, session)
        self.assertEqual(conn.timeout, 17.0)
        self.assertEqual(conn.to_config().theme, "dusk")
        self.assertIs(conn.to_config().show_commands_in_z1, True)
        with mock.patch.dict("os.environ", {"YOKE_TIMEOUT": "9"}):
            self.assertEqual(connection_from_env(store, session).timeout, 9.0)


if __name__ == "__main__":
    unittest.main()
