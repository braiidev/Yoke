import tempfile
import unittest
from pathlib import Path

from yoke.tools import ToolError, execute


class ToolsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "a.txt").write_text("hola\nmundo\n", encoding="utf-8")
        (self.root / "sub").mkdir()
        (self.root / "sub" / "b.txt").write_text("otra linea\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_read_with_offset(self) -> None:
        output = execute(
            "read", {"path": "a.txt", "offset": 2, "limit": 1}, str(self.root)
        )
        self.assertIn("mundo", output)
        self.assertNotIn("hola", output)

    def test_write_creates_parents_and_overwrites(self) -> None:
        execute(
            "write", {"path": "nuevo/dir/x.txt", "content": "uno\n"}, str(self.root)
        )
        target = self.root / "nuevo" / "dir" / "x.txt"
        self.assertEqual(target.read_text(encoding="utf-8"), "uno\n")
        execute("write", {"path": "nuevo/dir/x.txt", "content": "dos\n"}, str(self.root))
        self.assertEqual(target.read_text(encoding="utf-8"), "dos\n")

    def test_edit_replaces_unique_text(self) -> None:
        output = execute(
            "edit", {"path": "a.txt", "old": "mundo", "new": "tierra"}, str(self.root)
        )
        self.assertIn("1 reemplazo", output)
        self.assertEqual(
            (self.root / "a.txt").read_text(encoding="utf-8"), "hola\ntierra\n"
        )

    def test_edit_missing_or_ambiguous_old_fails(self) -> None:
        with self.assertRaises(ToolError):
            execute(
                "edit", {"path": "a.txt", "old": "nada", "new": "x"}, str(self.root)
            )
        (self.root / "dup.txt").write_text("aa aa", encoding="utf-8")
        with self.assertRaises(ToolError):
            execute(
                "edit", {"path": "dup.txt", "old": "aa", "new": "b"}, str(self.root)
            )

    def test_bash_runs_command(self) -> None:
        output = execute("bash", {"command": "printf hola"}, str(self.root))
        self.assertIn("código: 0", output)
        self.assertIn("hola", output)

    def test_bash_nonzero_raises_with_code_and_real_output(self) -> None:
        with self.assertRaises(ToolError) as ctx:
            execute("bash", {"command": "printf 'falló'; echo 'no existe' >&2; exit 127"}, str(self.root))
        self.assertIn("código: 127", str(ctx.exception))
        self.assertIn("falló", str(ctx.exception))
        self.assertIn("no existe", str(ctx.exception))

    def test_bash_strips_ansi_escapes(self) -> None:
        output = execute(
            "bash",
            {"command": r"printf '\033[38;5;226msunny\033[0m\n'"},
            str(self.root),
        )
        self.assertIn("código: 0", output)
        self.assertIn("sunny", output)
        self.assertNotIn("\x1b", output)

    def test_search(self) -> None:
        output = execute("search", {"query": "mundo"}, str(self.root))
        self.assertTrue(output.startswith("1 coincidencia"))
        self.assertIn("a.txt:2", output)

    def test_search_in_specific_file(self) -> None:
        output = execute(
            "search", {"query": "linea", "path": "sub/b.txt"}, str(self.root)
        )
        self.assertIn("b.txt:1", output)
        output = execute(
            "search", {"query": "hola", "path": "sub/b.txt"}, str(self.root)
        )
        self.assertEqual(output, "0 coincidencias")
        with self.assertRaises(ToolError):
            execute("search", {"query": "x", "path": "no_existe.txt"}, str(self.root))

    def test_list(self) -> None:
        output = execute("list", {}, str(self.root))
        self.assertIn("a.txt", output)
        self.assertIn("sub/", output)
        self.assertIn("2 entradas", output)
        self.assertIn("b.txt", execute("list", {"path": "sub"}, str(self.root)))
        with self.assertRaises(ToolError):
            execute("list", {"path": "a.txt"}, str(self.root))
        with self.assertRaises(ToolError):
            execute("list", {"path": "no_existe"}, str(self.root))

    def test_missing_file(self) -> None:
        with self.assertRaises(ToolError):
            execute("read", {"path": "nope.txt"}, str(self.root))


if __name__ == "__main__":
    unittest.main()
