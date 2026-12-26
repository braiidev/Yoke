import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yoke.cli import _process_line
from yoke.connection import Connection, LiveClient, mask_key
from yoke.db import DEFAULT_BASE_URL, Config, Provider, Store, default_db_path
from yoke.gate import ScriptedGate
from yoke.menus import ScriptedIO, ShellState, dispatch
from yoke.models import Accion, Event, Risk, Turno
from yoke.operators import ModelError
from yoke.registry import Registry
from yoke.session import Session, default_session_dir


def _fake_models(base_url: str, api_key: str, timeout: float = 60) -> list[str]:
    return ["openai/gpt-oss-20b", "llama-3.3-70b"]


def _response(content: str = '{"ok":true}') -> mock.MagicMock:
    body = json.dumps({"choices": [{"message": {"content": content}}]}).encode(
        "utf-8"
    )
    response = mock.MagicMock()
    response.read.return_value = body
    response.__enter__.return_value = response
    response.__exit__.return_value = False
    return response


class MenusTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "yoke.db")
        self.registry = Registry(self.store)
        self.env = mock.patch.dict("os.environ", {"XDG_DATA_HOME": str(self.root)})
        self.env.start()
        self.session = Session.new(str(self.root))
        self.session_path = default_session_dir() / f"{self.session.id}.json"
        self.connection = Connection(base_url=DEFAULT_BASE_URL)
        self.io = ScriptedIO()
        self.state = ShellState(
            store=self.store,
            registry=self.registry,
            session=self.session,
            session_path=self.session_path,
            connection=self.connection,
            gate=ScriptedGate([]),
            io=self.io,
            models_fn=_fake_models,
        )

    def tearDown(self) -> None:
        self.env.stop()
        self.temp.cleanup()

    def test_provider_add_activates_with_first_model(self) -> None:
        self.io.answers = [
            "agregar",
            "groq",
            "https://api.groq.com/openai/v1",
            "sk-1234",
            "",
            "volver",
        ]
        dispatch(self.state, "provider")
        providers = self.store.providers()
        self.assertEqual([p.name for p in providers], ["groq"])
        self.assertEqual(self.connection.provider, "groq")
        self.assertEqual(self.connection.base_url, "https://api.groq.com/openai/v1")
        self.assertEqual(self.connection.api_key, "sk-1234")
        self.assertEqual(self.connection.model, "openai/gpt-oss-20b")
        config = self.store.get_config()
        self.assertEqual(config.provider, "groq")
        self.assertEqual(config.api_key, "")
        self.assertEqual(config.model, "openai/gpt-oss-20b")
        self.assertEqual(self.session.model, "openai/gpt-oss-20b")
        self.assertIn("****1234", self.io.text())
        self.assertNotIn("sk-1234", self.io.text())

    def test_provider_switch_anchors_last_model(self) -> None:
        self.store.save_provider(Provider("a", "https://a/v1", "key-a", last_model="model-a"))
        self.store.save_provider(Provider("b", "https://b/v1", "key-b", last_model="model-b"))
        self.io.answers = [
            "seleccionar", "b",
            "seleccionar", "a",
            "seleccionar", "b",
            "volver",
        ]
        dispatch(self.state, "provider")
        self.assertEqual(self.connection.provider, "b")
        self.assertEqual(self.connection.model, "model-b")
        self.assertEqual(self.connection.api_key, "key-b")
        self.assertEqual(self.store.get_config().base_url, "https://b/v1")
        self.assertEqual(self.store.get_config().model, "model-b")

    def test_provider_fallback_without_last_model_or_models(self) -> None:
        self.store.save_provider(Provider("local", "http://127.0.0.1:11434/v1", ""))
        self.state.models_fn = lambda *a, **kw: []
        self.io.answers = ["seleccionar", "local", "volver"]
        dispatch(self.state, "provider")
        self.assertEqual(self.connection.model, "")
        self.assertIn("Sin modelos disponibles", self.io.text())

    def test_provider_edit_and_delete_active_refused(self) -> None:
        self.store.save_provider(Provider("a", "https://a/v1", "key-a"))
        self.store.save_provider(Provider("b", "https://b/v1", "key-b"))
        self.connection.provider = "a"
        self.store.save_config(self.connection.to_config())
        self.io.answers = [
            "editar", "b", "https://b2/v1", "", "",
            "eliminar", "a",
            "eliminar", "b",
            "volver",
        ]
        dispatch(self.state, "provider")
        self.assertIsNone(self.store.get_provider("b"))
        self.assertIsNotNone(self.store.get_provider("a"))
        self.assertIn("No se puede eliminar el provider activo", self.io.text())
        self.assertIn("[OK] provider actualizado: b", self.io.text())

    def test_model_lists_and_persists_last_model(self) -> None:
        self.store.save_provider(Provider("groq", "https://api.groq.com/openai/v1", "k", last_model="openai/gpt-oss-20b"))
        self.connection.provider = "groq"
        self.connection.base_url = "https://api.groq.com/openai/v1"
        self.connection.api_key = "k"
        self.connection.model = "openai/gpt-oss-20b"
        self.io.answers = ["seleccionar", "2", "volver"]
        dispatch(self.state, "model")
        self.assertEqual(self.connection.model, "llama-3.3-70b")
        self.assertEqual(self.session.model, "llama-3.3-70b")
        self.assertEqual(self.store.get_config().model, "llama-3.3-70b")
        self.assertEqual(self.store.get_provider("groq").last_model, "llama-3.3-70b")
        self.assertIn("* openai/gpt-oss-20b", self.io.text())

    def test_model_error_still_shows_current_and_allows_manual(self) -> None:
        self.connection.model = "m-actual"
        self.state.models_fn = lambda *a, **kw: (_ for _ in ()).throw(ModelError("HTTP 401"))
        self.io.answers = ["ingresar", "m-manual", "volver"]
        dispatch(self.state, "model")
        self.assertEqual(self.connection.model, "m-manual")
        self.assertIn("current: * m-actual", self.io.text())
        self.assertIn("No se pudieron listar modelos: HTTP 401", self.io.text())

    def test_session_opens_previous_restoring_cwd(self) -> None:
        self.session.save(self.session_path)
        other_cwd = str(self.root / "otro")
        other = Session.new(other_cwd, "automatic")
        other.turnos = [Turno(peticion="hola", resultado="chau")]
        other_path = default_session_dir() / f"{other.id}.json"
        other.save(other_path)
        self.io.answers = ["abrir", other.id, "volver"]
        dispatch(self.state, "session")
        self.assertEqual(self.state.session.id, other.id)
        self.assertEqual(self.state.session.cwd, other.cwd)
        self.assertEqual(self.state.session.mode, "automatic")
        self.assertEqual(len(self.state.session.turnos), 1)
        self.assertEqual(self.state.session_path, other_path)
        self.assertTrue(self.session_path.exists())  # actual guardada al cambiar
        self.assertIn(other.id, self.io.text())

    def test_session_lists_all_with_star_on_current_and_protects_active(self) -> None:
        self.session.save(self.session_path)
        other = Session.new(str(self.root / "otro"))
        other_path = default_session_dir() / f"{other.id}.json"
        other.save(other_path)
        self.io.answers = [
            "abrir", self.session.id,
            "eliminar", self.session.id,
            "volver",
        ]
        dispatch(self.state, "session")
        text = self.io.text()
        self.assertIn("sesiones:", text)
        self.assertNotIn("sesiones previas:", text)
        self.assertIn(f"actual      : {self.session.id}", text)
        self.assertRegex(text, rf"\* \[\d+\] {self.session.id}")
        self.assertRegex(text, rf"\s+\[\d+\] {other.id}")
        self.assertIn("Ya es la sesión actual.", text)
        self.assertIn("No se puede eliminar la sesión activa", text)
        self.assertTrue(self.session_path.exists())
        self.assertTrue(other_path.exists())
        self.assertEqual(self.state.session.id, self.session.id)

    def test_session_lists_unsaved_current_with_star(self) -> None:
        other = Session.new(str(self.root / "otro"))
        other_path = default_session_dir() / f"{other.id}.json"
        other.save(other_path)
        self.assertFalse(self.session_path.exists())
        self.io.answers = ["volver"]
        dispatch(self.state, "session")
        text = self.io.text()
        self.assertRegex(text, rf"\* \[\d+\] {self.session.id}")
        self.assertRegex(text, rf"\s+\[\d+\] {other.id}")

    def test_session_can_delete_inactive_session(self) -> None:
        self.session.save(self.session_path)
        other = Session.new(str(self.root / "otro"))
        other_path = default_session_dir() / f"{other.id}.json"
        other.save(other_path)
        self.io.answers = ["eliminar", other.id, "volver"]
        dispatch(self.state, "session")
        self.assertFalse(other_path.exists())
        self.assertTrue(self.session_path.exists())
        self.assertIn(f"[OK] sesión eliminada: {other.id}", self.io.text())

    def test_mode_and_effort_mark_current_option(self) -> None:
        self.io.answers = ["volver"]
        dispatch(self.state, "mode")
        self.assertIn("* [ 1 ] Manual", self.io.text())
        self.session.mode = "automatic"
        self.io.output.clear()
        self.io.answers = ["volver"]
        dispatch(self.state, "mode")
        self.assertIn("* [ 2 ] Automática", self.io.text())
        self.connection.reasoning_effort = "low"
        self.io.output.clear()
        self.io.answers = ["volver"]
        dispatch(self.state, "effort")
        self.assertIn("* [ 2 ] Bajo", self.io.text())

    def test_history_shows_turnos_and_action_states(self) -> None:
        self.session.turnos = [
            Turno(
                peticion="leé a.txt",
                acciones=[
                    Accion(tool="read", arguments={"path": "a.txt"}, resultado="hola\nmundo", estado="ok"),
                    Accion(tool="bash", arguments={"command": "ls"}, error="Rechazado por el humano.", estado="rechazado"),
                ],
                resultado="Dice hola.",
            )
        ]
        dispatch(self.state, "history")
        text = self.io.text()
        self.assertIn("leé a.txt", text)
        self.assertIn("read {'path': 'a.txt'} => ok :: hola", text)
        self.assertIn("bash {'command': 'ls'} => rechazado", text)
        self.assertIn("respuesta: Dice hola.", text)

    def test_history_orders_newest_first_and_shows_timestamp(self) -> None:
        self.session.turnos = [
            Turno(peticion="primero", resultado="A"),
            Turno(peticion="segundo", resultado="B"),
            Turno(peticion="tercero", resultado="C"),
        ]
        self.session.events = [
            Event(type="user_message", turn=1, ts=1700000000.0, payload={}),
            Event(type="user_message", turn=2, ts=1700000060.0, payload={}),
            Event(type="user_message", turn=3, ts=1700000120.0, payload={}),
        ]
        self.io.answers = ["volver"]
        dispatch(self.state, "history")
        text = self.io.text()
        self.assertIn("3 turnos · más reciente arriba ([1] = último turno)", text)
        self.assertLess(text.index("[1] "), text.index("[2] "))
        self.assertLess(text.index("[2] "), text.index("[3] "))
        self.assertLess(text.index("[1] "), text.index("tercero"))
        self.assertLess(text.index("tercero"), text.index("segundo"))
        self.assertLess(text.index("segundo"), text.index("primero"))
        self.assertIn("[1] ", text)
        self.assertRegex(text, r"\[1\] \d{2}:\d{2}:\d{2} tercero")

    def test_history_shows_degradation_marker(self) -> None:
        self.session.turnos = [
            Turno(peticion="dime el clima", degradacion="unsupported",
                  resultado="No se pudo manejar la petición: dime el clima")
        ]
        self.io.answers = ["volver"]
        dispatch(self.state, "history")
        text = self.io.text()
        self.assertIn("dime el clima", text)
        self.assertIn("[DEGRADADO] unsupported", text)

    def test_history_clear_action(self) -> None:
        self.store.append_prompt_history("hola")
        memory_history = ["hola"]
        self.io.history = memory_history
        self.io.answers = ["limpiar historial", "volver"]
        dispatch(self.state, "history")
        self.assertEqual(self.store.load_prompt_history(), ["hola"])
        self.assertEqual(memory_history, ["hola"])

        self.io.answers = ["limpiar historial", "confirmar"]
        dispatch(self.state, "history")
        self.assertEqual(self.store.load_prompt_history(), [])
        self.assertEqual(memory_history, [])
        self.assertIn("[OK] historial de prompt limpiado", self.io.text())

    def test_discover_shows_risk_and_tags(self) -> None:
        self.io.answers = ["terminal", "volver"]
        dispatch(self.state, "discover")
        text = self.io.text()
        self.assertIn("- bash:", text)
        self.assertIn("[risk: exec]", text)
        self.assertIn("tags: ejecutar, comando, shell, terminal", text)

    def test_model_caches_catalog_within_submenu(self) -> None:
        calls: list[str] = []

        def counting_models(base_url: str, api_key: str, timeout: float = 60) -> list[str]:
            calls.append(base_url)
            return ["m1", "m2"]

        self.state.models_fn = counting_models
        self.io.answers = ["x", "volver"]  # "x" fuerza un repintado del submenú
        dispatch(self.state, "model")
        self.assertEqual(calls, [DEFAULT_BASE_URL])

    def test_config_is_yoke_only_without_credentials(self) -> None:
        self.connection.api_key = "sk-super-secreto-1234"
        self.connection.provider = "groq"
        self.connection.base_url = "https://api.groq.com/openai/v1"
        self.connection.model = "m1"
        self.connection.reasoning_effort = "low"
        self.io.answers = ["volver"]
        dispatch(self.state, "config")
        text = self.io.text()
        self.assertIn("-- /config --", text)
        self.assertIn("Tema", text)
        self.assertNotIn("(en caliente)", text)
        for secret in ("sk-super-secreto-1234", "****1234", "groq", "api.groq.com", "m1"):
            self.assertNotIn(secret, text)
        self.assertEqual(self.io.answers, [])

    def test_readonly_submenus_consume_volver(self) -> None:
        for name in ("help", "tools", "history", "config", "memory"):
            self.io.output.clear()
            self.io.answers = ["volver"]
            dispatch(self.state, name)
            self.assertEqual(self.io.answers, [], name)
            self.assertIn("[ volver ]", self.io.text(), name)

    def test_volver_at_main_prompt_is_a_real_request(self) -> None:
        from yoke.connection import connection_from_env

        client = mock.Mock()
        client.chat.side_effect = [
            '{"requests":[{"text":"volver","kind":"chat"}]}',
            "No hice nada.",
        ]
        _process_line(
            self.session,
            self.registry,
            ScriptedGate([]),
            client,
            self.session_path,
            "volver",
            store=self.store,
            state=self.state,
        )
        self.assertEqual(client.chat.call_count, 2)
        self.assertEqual(self.session.turn, 1)
        self.assertEqual(len(self.session.turnos), 1)

    def test_command_lines_do_not_increment_turn(self) -> None:
        self.io.answers = ["volver"]
        dispatch(self.state, "help")
        self.io.answers = ["automatic", "volver"]
        dispatch(self.state, "mode")
        self.assertEqual(self.session.turn, 0)
        client = mock.Mock()
        client.chat.side_effect = [
            '{"requests":[{"text":"hola","kind":"chat"}]}',
            "Hola.",
        ]
        _process_line(
            self.session,
            self.registry,
            ScriptedGate([]),
            client,
            self.session_path,
            "hola",
            store=self.store,
            state=self.state,
        )
        self.assertEqual(self.session.turn, 1)
        self.assertEqual(len(self.session.turnos), 1)

    def test_api_key_single_source_of_truth(self) -> None:
        from yoke.connection import connection_from_env

        self.store.save_provider(
            Provider("groq", "https://api.groq.com/openai/v1", "k-proveedor", last_model="m1")
        )
        self.store.save_config(
            Config(provider="groq", base_url="https://api.groq.com/openai/v1", model="m1", api_key="vieja")
        )
        self.assertEqual(connection_from_env(self.store, self.session).api_key, "k-proveedor")
        with mock.patch.dict("os.environ", {"YOKE_API_KEY": "k-env"}):
            self.assertEqual(connection_from_env(self.store, self.session).api_key, "k-env")
        self.store.save_config(Config(api_key="k-directa", model="m1"))
        self.assertEqual(connection_from_env(self.store, self.session).api_key, "k-directa")

    def test_effort_none_disables_and_persists(self) -> None:
        self.store.save_provider(Provider("a", "https://a/v1", "k", reasoning_effort="low"))
        self.connection.provider = "a"
        self.connection.reasoning_effort = "low"
        self.io.answers = ["none", "volver"]
        dispatch(self.state, "effort")
        self.assertIsNone(self.connection.reasoning_effort)
        self.assertIsNone(self.store.get_config().reasoning_effort)
        self.assertIsNone(self.store.get_provider("a").reasoning_effort)

    def test_mode_discover_new_and_memory(self) -> None:
        self.io.answers = ["automatic", "volver"]
        dispatch(self.state, "mode")
        self.assertEqual(self.session.mode, "automatic")
        self.io.answers = ["terminal", "volver"]
        dispatch(self.state, "discover")
        self.assertIn("- bash:", self.io.text())
        self.assertTrue(any(e.type == "discovery" for e in self.session.events))

        old_id = self.session.id
        self.io.answers = ["confirmar", ""]
        dispatch(self.state, "new")
        self.assertNotEqual(self.session.id, old_id)
        self.assertEqual(self.session.mode, "automatic")
        self.assertEqual(self.session.nombre, "")
        self.assertTrue((default_session_dir() / f"{old_id}.json").exists())

        dispatch(self.state, "memory")
        self.assertIn("Idea, sin datos", self.io.text())

    def test_commands_use_submenus_without_args(self) -> None:
        result = dispatch(self.state, "tools", "extra")
        self.assertEqual(result, "ok")
        self.assertIn("sin argumentos", self.io.text())
        self.assertRegex(self.io.text(), rf"\[\d+\] bash \[exec\]")
        self.assertEqual(dispatch(self.state, "quit"), "quit")

    def test_tools_crud_roundtrip_and_hot_reload(self) -> None:
        self.io.answers = [
            "agregar",
            "git",
            "Estado del repositorio",
            "read",
            '{"type":"object","properties":{}}',
            '["git","repo"]',
            "seleccionar",
            "git",
            "volver",
        ]
        dispatch(self.state, "tools")
        text = self.io.text()
        self.assertIn("[OK] herramienta agregada: git", text)
        self.assertIn("Sin código de ejecución", text)
        self.assertIn("cantidad: 7", text)
        self.assertIn("seleccionada: git", text)
        self.assertNotIn("actual:", text)
        self.assertNotIn("en sqlite", text)
        self.assertRegex(text, r"\* \[7\] git \[read\]")
        self.assertEqual(self.registry.get("git").description, "Estado del repositorio")
        self.assertEqual(self.registry.get("git").tags, ("git", "repo"))
        self.assertIn("git", [t.name for t in self.registry.discover("git")])

        self.io.output.clear()
        self.io.answers = ["editar", "git", "", "exec", "", '["vcs"]', "volver"]
        dispatch(self.state, "tools")
        self.assertIn("[OK] herramienta actualizada: git", self.io.text())
        self.assertEqual(self.registry.get("git").risk, Risk.EXEC)
        self.assertEqual(self.registry.get("git").tags, ("vcs",))

        self.io.output.clear()
        self.io.answers = ["eliminar", "git", "confirmar", "volver"]
        dispatch(self.state, "tools")
        self.assertIn("[OK] herramienta eliminada: git", self.io.text())
        self.assertIsNone(self.registry.get("git"))

    def test_tools_protect_bootstrap_and_validate_json(self) -> None:
        self.io.answers = ["editar", "bash", "volver"]
        dispatch(self.state, "tools")
        self.assertIn("predeterminadas no se modifican", self.io.text())
        self.io.output.clear()
        self.io.answers = ["eliminar", "bash", "volver"]
        dispatch(self.state, "tools")
        self.assertIn("predeterminadas no se eliminan", self.io.text())
        self.assertIsNotNone(self.registry.get("bash"))
        self.io.output.clear()
        self.io.answers = ["agregar", "otra", "desc", "net", "{mal", "volver"]
        dispatch(self.state, "tools")
        self.assertIn("JSON inválido", self.io.text())
        self.assertIsNone(self.registry.get("otra"))

    def test_live_client_uses_hot_swapped_connection(self) -> None:
        self.connection.base_url = "https://a/v1"
        self.connection.api_key = "key-a"
        self.connection.model = "m1"
        live = LiveClient(self.connection)
        captured = []

        def fake_urlopen(request, timeout):
            captured.append(
                (request.full_url, json.loads(request.data.decode("utf-8"))["model"])
            )
            return _response()

        self.state.models_fn = _fake_models
        self.store.save_provider(Provider("b", "https://b/v1", "key-b", last_model="m2"))
        self.io.answers = ["seleccionar", "b", "volver"]
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            live.chat([{"role": "user", "content": "hola"}])
            result = _process_line(
                self.session,
                self.registry,
                self.state.gate,
                live,
                self.session_path,
                "/provider",
                store=self.store,
                state=self.state,
            )
            self.assertEqual(result, "ok")
            live.chat([{"role": "user", "content": "hola"}])
        # Primera llamada con m1; la segunda ya usa m2 del provider activado
        self.assertEqual(
            captured,
            [("https://a/v1/chat/completions", "m1"), ("https://b/v1/chat/completions", "m2")],
        )

    def test_main_saves_new_session_at_its_own_path(self) -> None:
        from yoke.cli import main

        Store().save_config(Config(api_key="sk-1234", model="m1"))
        with mock.patch("builtins.input", side_effect=["/new", "confirmar", "", "/quit"]):
            with mock.patch("builtins.print") as printed:
                code = main([])
        self.assertEqual(code, 0)
        files = list((default_session_dir()).glob("*.json"))
        self.assertEqual(len(files), 2)  # anterior + nueva
        saved = [str(call.args[0]) for call in printed.call_args_list]
        new_id = next(
            line.split("sesión nueva: ")[1].split()[0]
            for line in saved
            if "sesión nueva: " in line
        )
        self.assertTrue(any(f"sesión guardada: " in line and new_id in line for line in saved))
        self.assertTrue((default_session_dir() / f"{new_id}.json").exists())

    def test_main_enters_repl_without_connection_and_configures_in_place(self) -> None:
        from yoke import menus
        from yoke.cli import main

        _activate_real = menus.activate_provider

        with mock.patch.dict(
            "os.environ",
            {"XDG_DATA_HOME": str(self.root), "TERM": "dumb", "YOKE_UI": "plain"},
            clear=True,
        ):
            with mock.patch(
                "yoke.menus.activate_provider",
                side_effect=lambda store, conn, session, provider, models_fn=None: (
                    _activate_real(store, conn, session, provider, _fake_models)
                ),
            ):
                with mock.patch("builtins.input", side_effect=[
                    "hola",  # sin conexión: error controlado, no corta el REPL
                    "/provider",
                    "agregar",
                    "groq",
                    "https://api.groq.com/openai/v1",
                    "sk-1234",
                    "",  # effort
                    "",  # volver del submenú
                    "/quit",
                ]):
                    with mock.patch("builtins.print") as printed:
                        code = main([])
        lines = [str(c.args[0]) if c.args else "" for c in printed.call_args_list]
        self.assertEqual(code, 0)
        self.assertTrue(any("sin conexión:" in line for line in lines))
        self.assertTrue(any(
            line.startswith("Error:") and "Operador IA sin configuración" in line
            for line in lines
        ))
        store = Store(default_db_path())
        provider = store.get_provider("groq")
        self.assertIsNotNone(provider)
        self.assertEqual(provider.api_key, "sk-1234")
        self.assertEqual(store.get_config().model, "openai/gpt-oss-20b")
        self.assertTrue(any("[OK] provider agregado: groq" in line for line in lines))

    def test_mask_key(self) -> None:
        self.assertEqual(mask_key("sk-1234"), "****1234")
        self.assertEqual(mask_key(""), "(sin key)")


    def test_config_edits_theme_and_validates_input(self) -> None:
        class _RecordingIO(ScriptedIO):
            def __init__(self, answers: list[str]) -> None:
                super().__init__(answers)
                self.applied: list[Config] = []

            def set_config(self, config: Config) -> None:
                self.applied.append(config)

        io = _RecordingIO(
            ["editar", "1", "inexistente", "editar", "1", "dusk", "volver"]
        )
        self.state.io = io
        dispatch(self.state, "config")
        text = io.text()
        self.assertIn("Elegí uno de:", text)
        self.assertIn("[OK] Tema: Atardecer", text)
        self.assertEqual(self.store.get_config().theme, "dusk")
        self.assertEqual(self.connection.config.theme, "dusk")
        self.assertEqual(len(io.applied), 1)
        self.assertEqual(io.applied[0].theme, "dusk")
        self.assertEqual(io.answers, [])

    def test_config_sets_bool_int_and_restores_default(self) -> None:
        self.io.answers = [
            "editar", "2", "on",
            "editar", "9", "12.5",
            "editar", "12", "7",
            "editar", "12", "-",
            "volver",
        ]
        dispatch(self.state, "config")
        config = self.store.get_config()
        self.assertIs(config.show_commands_in_z1, True)
        self.assertEqual(config.request_timeout, 12.5)
        self.assertEqual(self.connection.timeout, 12.5)
        self.assertEqual(config.suggestions_limit, 5)  # '-' restaura default

    def test_config_edits_show_icons_and_restores_default(self) -> None:
        self.io.answers = [
            "editar", "13", "off",
            "editar", "13", "-",
            "volver",
        ]
        dispatch(self.state, "config")
        text = self.io.text()
        self.assertIn("[OK] Iconos en Z1: No", text)
        self.assertIs(self.store.get_config().show_icons, True)
        self.assertIs(self.connection.config.show_icons, True)

    def test_config_edits_retry_mode(self) -> None:
        self.io.answers = ["editar", "14", "manual", "volver"]
        dispatch(self.state, "config")
        self.assertEqual(self.store.get_config().retry_mode, "manual")
        self.assertEqual(self.connection.config.retry_mode, "manual")
        self.assertIn("[OK] Reintentos: Manual", self.io.text())

    def test_model_cache_ttl_reuses_catalog_across_visits(self) -> None:
        config = self.store.get_config()
        config.models_cache_ttl = 60
        self.store.save_config(config)
        calls = []

        def models_fn(base_url, api_key, timeout=60):
            calls.append(timeout)
            return ["m1"]

        self.state.models_fn = models_fn
        self.io.answers = ["volver", "volver"]
        dispatch(self.state, "model")
        dispatch(self.state, "model")
        self.assertEqual(len(calls), 1)

    def test_help_is_clean_without_crutches_or_risk_jargon(self) -> None:
        self.io.answers = ["volver"]
        dispatch(self.state, "help")
        text = self.io.text()
        self.assertIn("Comandos:", text)
        self.assertIn("Aprobación:", text)
        self.assertIn("manual      pide confirmación", text)
        self.assertIn("automática  aprueba lectura y escritura", text)
        for stale in ("sin argumentos", "gobernado por", "READ/WRITE", "sqlite", "(none = apagado)"):
            self.assertNotIn(stale, text)

    def test_effort_marks_current_without_actual_line(self) -> None:
        self.connection.reasoning_effort = "low"
        self.io.answers = ["volver"]
        dispatch(self.state, "effort")
        text = self.io.text()
        self.assertIn("* [ 2 ] Bajo", text)
        self.assertNotIn("actual:", text)
        self.assertNotIn("(none = apagado)", text)

    def test_provider_aligned_spanish_labels_without_snake_case(self) -> None:
        self.connection.api_key = "sk-1234"
        self.store.save_provider(
            Provider("groq", "https://api.groq.com/openai/v1", "sk-1234")
        )
        self.io.answers = ["volver"]
        dispatch(self.state, "provider")
        text = self.io.text()
        self.assertIn("proveedor: ", text)
        self.assertIn("dirección: https://api.groq.com/openai/v1", text)
        self.assertIn("clave    : ****1234", text)
        self.assertIn("esfuerzo : none", text)
        self.assertIn("  proveedores:", text)
        for stale in ("base_url", "api_key", "providers guardados", "actual:"):
            self.assertNotIn(stale, text)

    def test_tools_aligned_detail_and_spanish_prompts(self) -> None:
        self.io.answers = [
            "agregar",
            "git",
            "Estado del repositorio",
            "read",
            "",
            "",
            "volver",
        ]
        dispatch(self.state, "tools")
        text = self.io.text()
        self.assertIn("cantidad: 6", text)
        self.assertIn("seleccionada: git", text)
        self.assertIn("riesgo      : read", text)
        self.assertIn("etiquetas   : (sin etiquetas)", text)
        self.assertIn("parámetros  :", text)
        self.assertNotIn("actual:", text)
        self.assertNotIn("en sqlite", text)
        self.assertNotIn("JSON inválido", text)

    def test_session_name_optional_rename_and_persistence(self) -> None:
        self.io.answers = ["confirmar", "trabajo"]
        dispatch(self.state, "new")
        self.assertEqual(self.session.nombre, "trabajo")
        self.session_path = default_session_dir() / f"{self.session.id}.json"
        saved = json.loads(self.session_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["nombre"], "trabajo")

        self.io.output.clear()
        self.io.answers = ["renombrar", self.session.id, "personal", "volver"]
        dispatch(self.state, "session")
        self.assertEqual(self.session.nombre, "personal")
        saved = json.loads(self.session_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["nombre"], "personal")
        text = self.io.text()
        self.assertIn("nombre      : personal", text)
        self.assertIn(f"· personal  turnos:", text)
        self.assertIn("[OK] nombre actualizado:", text)

        self.io.output.clear()
        self.io.answers = ["renombrar", self.session.id, "", "volver"]
        dispatch(self.state, "session")
        self.assertEqual(self.session.nombre, "")
        self.assertEqual(json.loads(self.session_path.read_text(encoding="utf-8"))["nombre"], "")

    def test_session_loads_legacy_json_without_nombre(self) -> None:
        self.session.nombre = "vieja"
        self.session.save(self.session_path)
        data = json.loads(self.session_path.read_text(encoding="utf-8"))
        del data["nombre"]
        self.session_path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(Session.load(self.session_path).nombre, "")

    def test_history_ver_pareja_shows_full_qa_without_truncation(self) -> None:
        long_question = "P" * 260
        long_answer = "R" * 320
        self.session.turnos = [
            Turno(peticion="primero", resultado="A"),
            Turno(peticion=long_question, resultado=long_answer),
        ]
        # [1] = último turno; "ver pareja" en modo plano pide el número.
        self.io.answers = ["ver pareja", "1", "volver", "volver"]
        dispatch(self.state, "history")
        text = self.io.text()
        self.assertIn(long_question, text)
        self.assertIn(long_answer, text)
        self.assertIn("-- /history · pareja 1 --", text)
        self.assertIn("pedido      :", text)
        self.assertIn("respuesta   :", text)
        self.assertIn("[1] ", text)
        self.assertIn("[2] ", text)  # sin filtrar el listado

    def test_cd_changes_only_the_session_path(self) -> None:
        other = self.root / "otro"
        other.mkdir()
        nested = other / "interno"
        nested.mkdir()
        process_cwd = os.getcwd()
        dispatch(self.state, "cd", str(other))
        self.assertEqual(self.session.cwd, str(other))
        self.assertEqual(os.getcwd(), process_cwd)
        self.assertEqual(self.store.get_config().default_cwd, "")
        self.assertIn(f"[OK] path: {other}", self.io.text())

        # Relativa al path de la sesión, no al cwd del proceso.
        dispatch(self.state, "cd", "interno")
        self.assertEqual(self.session.cwd, str(nested))
        dispatch(self.state, "cd", "..")
        self.assertEqual(self.session.cwd, str(other))

        dispatch(self.state, "cd", str(self.root / "no-existe"))
        self.assertEqual(self.session.cwd, str(other))
        self.assertIn("[ERROR] La ruta no es un directorio existente.", self.io.text())

    def test_cd_without_argument_asks_ruta_and_applies(self) -> None:
        other = self.root / "otro"
        other.mkdir()
        self.io.answers = [str(other)]
        dispatch(self.state, "cd")
        self.assertEqual(self.session.cwd, str(other))
        self.assertIn("  path  : ", self.io.text())
        self.assertIn(f"[OK] path: {other}", self.io.text())

    def test_session_uses_path_label_instead_of_cwd(self) -> None:
        self.io.answers = ["volver"]
        dispatch(self.state, "session")
        text = self.io.text()
        self.assertIn("path        : ", text)
        self.assertNotIn("cwd:", text)

    def test_config_path_field_uses_spanish_message_and_ruta_label(self) -> None:
        from yoke.inline import INLINE_CONFIG_BY_KEY
        from yoke.ui_format import is_ruta_prompt, prompt_label

        field = INLINE_CONFIG_BY_KEY["default_cwd"]
        (self.root / "otro").mkdir()
        prompt = field.field_prompt("")
        self.assertIn("(path actual)", prompt)
        self.assertEqual(prompt_label("field", prompt=prompt), "ruta: ")
        self.assertTrue(is_ruta_prompt(prompt))
        self.assertEqual(field.parse("otro", base=str(self.root))[0], str(self.root / "otro"))
        self.assertEqual(
            field.parse("no-existe", base=str(self.root))[1],
            "La ruta debe ser un directorio existente.",
        )

    def test_clear_calls_clear_panel_without_touching_history(self) -> None:
        from yoke.menus import HELP

        self.assertIn("/clear", HELP)
        self.assertIn("no elimina historial, solo la vista", HELP)
        with mock.patch.object(self.io, "clear_panel") as cleared:
            self.assertEqual(dispatch(self.state, "clear"), "ok")
            cleared.assert_called_once_with()
        self.assertEqual(self.io.text(), "")
        self.assertEqual(dispatch(self.state, "clear", "foo"), "ok")
        self.assertIn("Los comandos usan submenú; sin argumentos.", self.io.text())

    def test_history_pair_gesture_from_z2_directly(self) -> None:
        self.session.turnos = [Turno(peticion="uno", resultado="Uno"), Turno(peticion="dos", resultado="Dos")]
        self.io.answers = ["__pair__:2", "volver", "volver"]
        dispatch(self.state, "history")
        text = self.io.text()
        self.assertIn("-- /history · pareja 2 --", text)
        self.assertIn("pedido      : uno", text)
        self.assertIn("respuesta   : Uno", text)
        self.assertEqual(self.io.answers, [])


if __name__ == "__main__":
    unittest.main()
