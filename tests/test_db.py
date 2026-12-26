import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from yoke.db import CONFIG_EXTRA_DEFAULTS, Config, Provider, Store
from yoke.models import Risk, ToolManifest


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "yoke.db"
        self.store = Store(self.path)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_three_tables_created(self) -> None:
        with closing(sqlite3.connect(self.path)) as conn:
            names = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        self.assertTrue({"config", "tools", "execution_log"} <= names)

    def test_bootstrap_six_tools(self) -> None:
        tools = self.store.active_tools()
        self.assertEqual(
            [t.name for t in tools],
            ["read", "write", "edit", "search", "list", "bash"],
        )
        self.assertEqual(
            [t.risk for t in tools],
            [
                Risk.READ,
                Risk.WRITE,
                Risk.WRITE,
                Risk.READ,
                Risk.READ,
                Risk.EXEC,
            ],
        )
        self.assertIsNotNone(self.store.get_tool("list"))
        self.assertIsNone(self.store.get_tool("git"))
        self.assertEqual(self.store.get_tool("bash").tags, ("ejecutar", "comando", "shell", "terminal"))
        self.assertEqual(self.store.get_tool("search").tags, ("buscar", "grep", "texto", "archivo", "directorio"))
        self.assertIn("ls", self.store.get_tool("list").tags)

    def test_save_and_delete_custom_tool(self) -> None:
        manifest = ToolManifest(
            name="git",
            description="Estado del repositorio",
            parameters={"type": "object"},
            risk=Risk.READ,
            tags=("git", "repo"),
        )
        self.store.save_tool(manifest)
        self.assertEqual(self.store.get_tool("git"), manifest)
        self.assertTrue(self.store.delete_tool("git"))
        self.assertIsNone(self.store.get_tool("git"))
        self.assertFalse(self.store.delete_tool("git"))

    def test_bootstrap_tools_are_immutable_via_store(self) -> None:
        with self.assertRaises(ValueError):
            self.store.save_tool(
                ToolManifest("bash", "otra", {}, Risk.READ)
            )
        with self.assertRaises(ValueError):
            self.store.delete_tool("bash")
        self.assertEqual(self.store.get_tool("bash").risk, Risk.EXEC)

    def test_catalog_edit_survives_new_store(self) -> None:
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute(
                "UPDATE tools SET risk = ? WHERE nombre = ?",
                (Risk.READ.value, "bash"),
            )
            conn.commit()
        reopened = Store(self.path)
        self.assertEqual(reopened.get_tool("bash").risk, Risk.READ)
        self.assertEqual(len(reopened.active_tools()), 6)

    def test_discover_over_sqlite_catalog(self) -> None:
        names = [m.name for m in self.store.discover("listar directorio")]
        self.assertIn("list", names)
        names = [m.name for m in self.store.discover("buscar texto")]
        self.assertIn("search", names)

    def test_old_db_without_tags_is_rebuilt(self) -> None:
        path = Path(self.temp.name) / "old.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE config (id INTEGER PRIMARY KEY CHECK (id = 1), base_url TEXT, api_key TEXT, model TEXT, reasoning_effort TEXT);
            CREATE TABLE tools (nombre TEXT PRIMARY KEY, descripcion TEXT NOT NULL, risk TEXT NOT NULL, parameters TEXT NOT NULL);
            CREATE TABLE execution_log (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, timestamp REAL, tool TEXT, arguments TEXT, resultado_o_error TEXT, estado TEXT);
            INSERT INTO tools VALUES ('read','d','read','{}');
            """
        )
        conn.commit()
        conn.close()
        store = Store(path)
        self.assertEqual([m.name for m in store.active_tools()], ["read", "write", "edit", "search", "list", "bash"])
        self.assertEqual([m.name for m in store.discover("terminal")], ["bash"])
        self.assertEqual([m.name for m in store.discover("grep")], ["search"])

    def test_config_single_row(self) -> None:
        self.assertEqual(self.store.get_config(), Config())
        self.store.save_config(
            Config(
                base_url="https://api.example/v1",
                api_key="secret",
                model="demo",
                reasoning_effort="low",
            )
        )
        self.store.save_config(Config(api_key="otra", model="otro"))
        with closing(sqlite3.connect(self.path)) as conn:
            count = conn.execute("SELECT COUNT(*) FROM config").fetchone()[0]
        self.assertEqual(count, 1)
        self.assertEqual(self.store.get_config().api_key, "otra")
        self.assertEqual(self.store.get_config().model, "otro")
        self.assertIsNone(self.store.get_config().reasoning_effort)
        self.assertIs(self.store.get_config().show_icons, True)
        self.store.save_config(Config(show_icons=False))
        self.assertIs(self.store.get_config().show_icons, False)

    def test_execution_log_is_append_only_audit(self) -> None:
        self.store.log_execution(
            "ses1", 1.0, "read", {"path": "a.txt"}, "hola", "ok"
        )
        self.store.log_execution(
            "ses2", 2.0, "bash", {"command": "rm -rf x"}, "Rechazado", "rechazado"
        )
        rows = self.store.executions()
        self.assertEqual([r["estado"] for r in rows], ["rechazado", "ok"])
        self.assertEqual(rows[1]["arguments"], {"path": "a.txt"})
        self.assertEqual(rows[0]["session_id"], "ses2")

    def test_providers_crud_persists_and_active_in_config(self) -> None:
        self.assertEqual(self.store.providers(), [])
        self.store.save_provider(
            Provider("groq", "https://api.groq.com/openai/v1", "k1", "low", "m1")
        )
        self.store.save_provider(Provider("local", "http://127.0.0.1:11434/v1", ""))
        reopened = Store(self.path)
        self.assertEqual([p.name for p in reopened.providers()], ["groq", "local"])
        self.assertEqual(
            reopened.get_provider("groq"),
            Provider("groq", "https://api.groq.com/openai/v1", "k1", "low", "m1"),
        )
        config = reopened.get_config()
        config.provider = "groq"
        reopened.save_config(config)
        self.assertEqual(Store(self.path).get_config().provider, "groq")
        self.assertTrue(reopened.delete_provider("local"))
        self.assertIsNone(Store(self.path).get_provider("local"))
        self.assertFalse(reopened.delete_provider("inexistente"))

    def test_old_db_without_provider_column_is_migrated(self) -> None:
        path = Path(self.temp.name) / "old.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE config (id INTEGER PRIMARY KEY CHECK (id = 1), base_url TEXT, api_key TEXT, model TEXT, reasoning_effort TEXT);
            CREATE TABLE tools (nombre TEXT PRIMARY KEY, descripcion TEXT NOT NULL, risk TEXT NOT NULL, parameters TEXT NOT NULL, tags TEXT NOT NULL);
            CREATE TABLE execution_log (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, timestamp REAL, tool TEXT, arguments TEXT, resultado_o_error TEXT, estado TEXT);
            """
        )
        conn.commit()
        conn.close()
        store = Store(path)
        self.assertIsNone(store.get_config().provider)
        self.assertEqual(store.providers(), [])
        with closing(sqlite3.connect(path)) as migrated:
            names = {
                row[0]
                for row in migrated.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        self.assertTrue({"config", "tools", "execution_log", "providers"} <= names)

    def test_api_key_not_duplicated_when_provider_active(self) -> None:
        self.store.save_provider(Provider("groq", "https://api.groq.com/openai/v1", "k-secreta"))
        self.store.save_config(
            Config(provider="groq", api_key="copia", model="m1")
        )
        self.assertEqual(self.store.get_config().api_key, "")
        self.assertEqual(self.store.get_provider("groq").api_key, "k-secreta")
        self.assertEqual(Store(self.path).get_config().api_key, "")
        # config directa (sin provider) sí guarda la key
        self.store.save_config(Config(api_key="k-directa", model="m1"))
        self.assertEqual(Store(self.path).get_config().api_key, "k-directa")

    def test_migration_cleans_duplicated_key_from_old_db(self) -> None:
        path = Path(self.temp.name) / "dup.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE config (id INTEGER PRIMARY KEY CHECK (id = 1), base_url TEXT, api_key TEXT, model TEXT, reasoning_effort TEXT, provider TEXT);
            CREATE TABLE providers (name TEXT PRIMARY KEY, base_url TEXT NOT NULL, api_key TEXT NOT NULL, reasoning_effort TEXT, last_model TEXT NOT NULL DEFAULT '');
            CREATE TABLE tools (nombre TEXT PRIMARY KEY, descripcion TEXT NOT NULL, risk TEXT NOT NULL, parameters TEXT NOT NULL, tags TEXT NOT NULL);
            CREATE TABLE execution_log (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, timestamp REAL, tool TEXT, arguments TEXT, resultado_o_error TEXT, estado TEXT);
            INSERT INTO providers VALUES ('groq','https://api.groq.com/openai/v1','k-secreta',NULL,'m1');
            INSERT INTO config VALUES (1,'https://api.groq.com/openai/v1','k-secreta','m1',NULL,'groq');
            """
        )
        conn.commit()
        conn.close()
        store = Store(path)
        self.assertEqual(store.get_config().api_key, "")
        self.assertEqual(store.get_provider("groq").api_key, "k-secreta")

    def test_prompt_history_skips_secrets_and_can_be_cleared(self) -> None:
        from yoke.db import looks_like_secret

        self.assertTrue(looks_like_secret("usá api_key=sk-1234567890abcdef"))
        self.assertTrue(looks_like_secret("Bearer abcdefgh123456"))
        self.assertTrue(looks_like_secret("mi contraseña es hola"))
        self.assertFalse(looks_like_secret("listá los archivos del proyecto"))

        self.store.append_prompt_history("hola")
        self.store.append_prompt_history("api_key=sk-1234567890abcdef")
        self.store.append_prompt_history("sk-1234567890abcdefghijk")
        self.store.append_prompt_history("otra pregunta")
        self.assertEqual(
            self.store.load_prompt_history(), ["hola", "otra pregunta"]
        )

        # Defensa en profundidad: historial preexistente con secretos no se carga.
        with self.store._connection() as conn:
            conn.execute(
                "INSERT INTO prompt_history (text, created_at) VALUES (?, 0)",
                ("token=secreto-viejo",),
            )
        self.assertEqual(
            self.store.load_prompt_history(), ["hola", "otra pregunta"]
        )
        self.store.clear_prompt_history()
        self.assertEqual(self.store.load_prompt_history(), [])

    def test_default_path_respects_xdg_data_home(self) -> None:
        with mock.patch.dict(
            "os.environ", {"XDG_DATA_HOME": self.temp.name}
        ):
            from yoke.db import default_db_path

            self.assertEqual(
                default_db_path(), Path(self.temp.name) / "yoke" / "yoke.db"
            )


    def test_config_extra_defaults_and_roundtrip(self) -> None:
        config = self.store.get_config()
        for name, (_ddl, default) in CONFIG_EXTRA_DEFAULTS.items():
            self.assertEqual(getattr(config, name), default, name)
        config.theme = "dusk"
        config.prompt_history_limit = 12
        config.show_commands_in_z1 = True
        config.request_timeout = 12.5
        config.always_scope = "persistent"
        config.suggestions_limit = 7
        config.retry_mode = "manual"
        self.store.save_config(config)
        loaded = self.store.get_config()
        self.assertEqual(loaded.theme, "dusk")
        self.assertEqual(loaded.prompt_history_limit, 12)
        self.assertIs(loaded.show_commands_in_z1, True)
        self.assertEqual(loaded.request_timeout, 12.5)
        self.assertEqual(loaded.always_scope, "persistent")
        self.assertEqual(loaded.suggestions_limit, 7)
        self.assertEqual(loaded.retry_mode, "manual")

    def test_config_extra_columns_migrate_old_schema(self) -> None:
        path = Path(self.temp.name) / "old.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                base_url TEXT NOT NULL,
                api_key TEXT NOT NULL,
                model TEXT NOT NULL,
                reasoning_effort TEXT
            );
            INSERT INTO config VALUES (1, 'https://x.test', 'k', 'm', NULL);
            """
        )
        conn.commit()
        conn.close()
        store = Store(path)
        config = store.get_config()
        self.assertEqual(config.provider, None)
        self.assertEqual(config.theme, "classic")
        self.assertEqual(config.prompt_history_limit, 500)
        self.assertIs(config.show_commands_in_z1, False)
        self.assertEqual(config.retry_mode, "auto")

    def test_prompt_history_respects_config_limit_and_filter(self) -> None:
        config = self.store.get_config()
        config.prompt_history_limit = 2
        self.store.save_config(config)
        for text in ("uno", "dos", "tres"):
            self.store.append_prompt_history(text)
        self.assertEqual(self.store.load_prompt_history(), ["dos", "tres"])
        config.prompt_history_limit = 0
        self.store.save_config(config)
        self.store.append_prompt_history("cuatro")
        self.assertEqual(self.store.load_prompt_history(), [])
        config.prompt_history_limit = 10
        config.history_filter_secrets = False
        self.store.save_config(config)
        self.store.append_prompt_history("token=abc123")
        self.assertEqual(self.store.load_prompt_history()[-1], "token=abc123")

    def test_always_allowed_persists_across_stores(self) -> None:
        key = "bash\0{\"command\": \"ls\"}"
        self.store.remember_always_allowed(key)
        self.store.remember_always_allowed(key)
        reopened = Store(self.path)
        self.assertEqual(reopened.always_allowed(), [key])
        reopened.clear_always_allowed()
        self.assertEqual(self.store.always_allowed(), [])


if __name__ == "__main__":
    unittest.main()
