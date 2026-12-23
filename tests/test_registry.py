import tempfile
import unittest
from pathlib import Path

from yoke.db import Store
from yoke.registry import Registry


class RegistryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "yoke.db")
        self.registry = Registry(self.store)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_active_six_tools_from_sqlite(self) -> None:
        self.assertEqual(
            [m.name for m in self.registry.active()],
            ["read", "write", "edit", "search", "list", "bash"],
        )

    def test_unregistered_tool_not_found(self) -> None:
        self.assertIsNone(self.registry.get("git"))
        self.assertEqual(self.registry.discover("git"), [])

    def test_discover_matches_description(self) -> None:
        names = [m.name for m in self.registry.discover("buscar texto")]
        self.assertIn("search", names)
        names = [m.name for m in self.registry.discover("escribir archivo")]
        self.assertIn("write", names)

    def test_discover_matches_word_prefix(self) -> None:
        names = [m.name for m in self.registry.discover("editar")]
        self.assertIn("edit", names)

    def test_discover_matches_tags(self) -> None:
        self.assertEqual([m.name for m in self.registry.discover("terminal")], ["bash"])
        self.assertEqual([m.name for m in self.registry.discover("grep")], ["search"])
        names = [m.name for m in self.registry.discover("ls")]
        self.assertIn("list", names)

    def test_discover_reflects_sqlite_edits(self) -> None:
        with self.store._connection() as conn:
            conn.execute(
                "UPDATE tools SET descripcion = ? WHERE nombre = ?",
                ("Controla el clima local", "list"),
            )
        names = [m.name for m in self.registry.discover("clima")]
        self.assertEqual(names, ["list"])


if __name__ == "__main__":
    unittest.main()
