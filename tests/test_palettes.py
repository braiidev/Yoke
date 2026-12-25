import unittest

from yoke.palettes import (
    PALETTE_NAMES,
    canonical_token,
    effective_palette,
    hex_to_256,
)
from yoke.ui_format import status_style


class PalettesTest(unittest.TestCase):
    def test_four_palettes_and_aliases(self) -> None:
        self.assertEqual(PALETTE_NAMES, ("classic", "dusk", "contrast", "mono"))
        self.assertEqual(canonical_token("muted"), "info")
        self.assertEqual(canonical_token("section"), "info")
        self.assertEqual(canonical_token("alerta"), "warn")
        self.assertEqual(canonical_token(""), "text")

    def test_256_hex_conversion_stays_in_range(self) -> None:
        for hex_color in ("#4da3ff", "#3fcf5f", "#ff5c5c", "#ffe400", "#d94fd9"):
            index = hex_to_256(hex_color)
            self.assertGreaterEqual(index, 16)
            self.assertLessEqual(index, 255)

    def test_16_colors_forces_classic_and_no_color_forces_mono(self) -> None:
        name, spec = effective_palette("dusk", 16)
        self.assertEqual(name, "classic")
        self.assertEqual(spec["info"][0], 4)  # azul ANSI
        self.assertIn("dim", spec["degraded"][1])
        self.assertIn("bold", spec["run"][1])

        name, spec = effective_palette("dusk", 0, no_color=True)
        self.assertEqual(name, "mono")
        self.assertTrue(all(color is None for color, _attrs in spec.values()))
        self.assertIn("underline", spec["info"][1])
        self.assertIn("bold", spec["error"][1])

    def test_256_colors_keeps_chosen_palette(self) -> None:
        name, spec = effective_palette("contrast", 256)
        self.assertEqual(name, "contrast")
        self.assertEqual(spec["info"][0], 231)  # blanco
        self.assertIn("underline", spec["error"][1])
        name, spec = effective_palette("mono", 256)
        self.assertEqual(name, "mono")
        self.assertTrue(all(color is None for color, _attrs in spec.values()))

    def test_response_is_dim_without_color_and_warn_keeps_yellow(self) -> None:
        for name in PALETTE_NAMES:
            for _colors in (8, 256):
                for no_color in (False, True):
                    _eff, spec = effective_palette(name, _colors, no_color=no_color)
                    color, attrs = spec["response"]
                    self.assertIsNone(color, (name, _colors, no_color))
                    self.assertEqual(attrs, frozenset({"dim"}))
                    self.assertEqual(spec["text"], (None, frozenset()))
        _eff, ansi8 = effective_palette("classic", 8)
        self.assertEqual(ansi8["warn"], (3, frozenset()))  # amarillo ANSI
        for name in ("classic", "dusk", "contrast"):
            _eff, spec = effective_palette(name, 256)
            index = spec["warn"][0]
            self.assertIsNotNone(index)
            assert index is not None
            cube = index - 16
            self.assertGreaterEqual(cube, 0)
            r, g, b = cube // 36, (cube % 36) // 6, cube % 6
            self.assertGreaterEqual(r, 3, name)  # amarillo/ámbar en el cubo 256
            self.assertGreaterEqual(g, 3, name)
            self.assertLessEqual(b, 2, name)

    def test_marker_styles_cover_all_symbols(self) -> None:
        markers = {
            "[RUN] bash: ls": "run",
            "[OK] listo": "ok",
            "[ERROR] falló": "error",
            "[CANCEL] rechazado": "cancel",
            "[DEGRADADO] unsupported": "degraded",
            "[WARN] no se pudo": "warn",
            "[INFO] nota": "info",
        }
        for text, expected in markers.items():
            self.assertEqual(status_style(text), expected)
        self.assertEqual(status_style("sin marcador"), "")


if __name__ == "__main__":
    unittest.main()
