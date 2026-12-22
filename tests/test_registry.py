import unittest

from repl_operador.registry import Registry


class RegistryTest(unittest.TestCase):
    def test_active_five_tools(self) -> None:
        registry = Registry()
        self.assertEqual(
            [m.name for m in registry.active()],
            ["read", "write", "edit", "bash", "search"],
        )

    def test_unregistered_tool_not_found(self) -> None:
        registry = Registry()
        self.assertIsNone(registry.get("git"))
        self.assertIsNone(registry.get("list"))
        self.assertEqual(registry.discover("git"), [])

    def test_discover_matches_description(self) -> None:
        registry = Registry()
        names = [m.name for m in registry.discover("buscar texto")]
        self.assertIn("search", names)
        names = [m.name for m in registry.discover("escribir archivo")]
        self.assertIn("write", names)

    def test_discover_matches_word_prefix(self) -> None:
        registry = Registry()
        names = [m.name for m in registry.discover("editar")]
        self.assertIn("edit", names)


if __name__ == "__main__":
    unittest.main()
