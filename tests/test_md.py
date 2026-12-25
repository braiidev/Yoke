import unittest

from yoke.md import render_markdown


def _text(rows):
    return ["".join(part for part, _ in row) for row in rows]


def _styles(rows):
    return [[style for _, style in row] for row in rows]


class MarkdownRenderTest(unittest.TestCase):
    def test_headings_bold_italic_and_code(self):
        rows = render_markdown(
            "# Título\n\ntexto **fuerte**, *suave* y `código`", 60
        )
        lines = _text(rows)
        self.assertEqual(lines[0], "Título")
        self.assertIn("md_heading", _styles(rows)[0])
        self.assertEqual(lines[1], "")
        self.assertEqual(lines[2], "texto fuerte, suave y código")
        styles = _styles(rows)[2]
        self.assertIn("md_bold", styles)
        self.assertIn("md_italic", styles)
        self.assertIn("md_code", styles)
        self.assertNotIn("**", lines[2])
        self.assertNotIn("`", lines[2])

    def test_lists_and_numbered_items(self):
        rows = render_markdown("- uno\n- dos\n\n1. primero\n2. segundo", 60)
        lines = _text(rows)
        self.assertEqual(lines[0], "• uno")
        self.assertEqual(lines[1], "• dos")
        self.assertIn("1. primero", lines)
        self.assertIn("2. segundo", lines)
        self.assertIn("md_list", _styles(rows)[0])
        plain = render_markdown("- uno", 60, unicode_ok=False)
        self.assertEqual(_text(plain), ["- uno"])

    def test_code_blocks_preserve_indentation_without_fences(self):
        rows = render_markdown("```python\nx = 1\n\n  y = 2\n```\ndespués", 60)
        lines = _text(rows)
        self.assertEqual(lines[:4], ["  x = 1", "", "    y = 2", "después"])
        self.assertEqual(_styles(rows)[0], ["md_code", "md_code"])
        self.assertFalse(any("```" in line for line in lines))

    def test_tables_align_and_never_truncate(self):
        source = "| nombre | detalle |\n|---|---|\n| a | uno |\n| bb | dos dos |\n| ccc | tres |"
        rows = render_markdown(source, 40)
        lines = _text(rows)
        self.assertTrue(all("│" in line for line in lines))
        self.assertFalse(any(set(line) == {"-", "|"} for line in lines))
        joined = " ".join(lines)
        for word in ("nombre", "detalle", "uno", "dos", "dos", "tres", "ccc"):
            self.assertIn(word, joined)
        self.assertIn("md_table_head", _styles(rows)[0])

        # Ancho angosto: las celdas largas se parten en varias filas, sin perder texto.
        narrow = _text(render_markdown("| a | b |\n|---|---|\n| alpha123456789 | beta123456789 |", 12))
        joined_narrow = " ".join(narrow)
        self.assertIn("alpha", joined_narrow)
        self.assertIn("beta", joined_narrow)

    def test_long_paragraph_wraps_and_hard_breaks_without_embedded_newlines(self):
        paragraph = "palabra " * 40
        rows = render_markdown(paragraph, 20)
        lines = _text(rows)
        self.assertGreater(len(lines), 10)
        self.assertTrue(all(len(line) <= 20 for line in lines))
        self.assertTrue(all("\n" not in part for row in rows for part, _ in row))
        self.assertEqual(" ".join(lines).split(), paragraph.split())

        long_word = "x" * 55
        broken = _text(render_markdown(long_word, 20))
        self.assertEqual("".join(line.strip() for line in broken), long_word)
        self.assertTrue(all(len(line) <= 20 for line in broken))

    def test_rule_and_quote(self):
        rows = render_markdown("---\n\n> una cita", 30)
        lines = _text(rows)
        self.assertEqual(lines[0], "─" * 30)
        self.assertIn("md_italic", _styles(rows)[2])
        self.assertIn("una cita", lines[2])


if __name__ == "__main__":
    unittest.main()
