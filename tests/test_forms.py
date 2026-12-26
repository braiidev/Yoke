"""Criterio único de campos discretos y formularios navegables en Z2."""
import curses
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yoke.connection import Connection
from yoke.db import DEFAULT_BASE_URL, Store
from yoke.gate import ScriptedGate
from yoke.inline import (
    CD_PATH_FIELD,
    EFFORT_FIELD,
    INLINE_CONFIG_BY_KEY,
    INLINE_CONFIG_FIELDS,
    MODE_CHOICES,
    PROVIDER_KEY_FIELD,
    RISK_FIELD,
    InlineField,
    inline_row,
)
from yoke.menus import ShellState, dispatch
from yoke.models import Risk
from yoke.registry import Registry
from yoke.session import Session

try:
    from .test_ui import _FakeWindow, _drawn, _view
except ImportError:  # unittest discover -s tests importa módulos top-level
    from test_ui import _FakeWindow, _drawn, _view


class CriterioCamposTest(unittest.TestCase):
    def test_gesto_derivado_de_cada_tipo(self):
        self.assertEqual(RISK_FIELD.action, "elegir")
        self.assertEqual(EFFORT_FIELD.action, "elegir")
        self.assertEqual(MODE_CHOICES[0][0], "manual")
        self.assertEqual(CD_PATH_FIELD.action, "escribir")
        self.assertEqual(PROVIDER_KEY_FIELD.action, "escribir")
        rotate = InlineField("x", "Existente", "rotate", choices=(("a", "Uno"), ("b", "Dos")))
        self.assertEqual(rotate.action, "rotar")

    def test_opciones_canonicas_y_etiquetas_visibles_compartidas(self):
        self.assertEqual(RISK_FIELD.parse("Escritura"), ("write", None))
        self.assertEqual(RISK_FIELD.parse("read"), ("read", None))
        self.assertEqual(RISK_FIELD.step_value("read", 1)[0], "write")
        self.assertEqual(EFFORT_FIELD.parse("Bajo"), ("low", None))
        self.assertEqual(EFFORT_FIELD.step_value("none", 1)[0], "low")
        row = inline_row(RISK_FIELD, "exec", 3)
        self.assertIn("[3] Riesgo", row)
        self.assertIn("Ejecución", row)
        self.assertNotIn("exec", row)
        for field in INLINE_CONFIG_FIELDS:
            self.assertNotIn("_", field.etiqueta)
        retry = INLINE_CONFIG_BY_KEY["retry_mode"]
        self.assertEqual(retry.etiqueta, "Reintentos")
        self.assertEqual(retry.parse("Automático"), ("auto", None))
        self.assertEqual(retry.parse("manual"), ("manual", None))
        self.assertIn("Manual", inline_row(retry, "manual", 14))

    def test_clave_nunca_se_muestra_en_claro(self):
        self.assertIn("****1234", PROVIDER_KEY_FIELD.display("sk-1234"))
        self.assertNotIn("sk-1234", PROVIDER_KEY_FIELD.display("sk-1234"))
        self.assertEqual(PROVIDER_KEY_FIELD.display(""), "(sin clave)")


class FormulariosZ2Test(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        with mock.patch.dict("os.environ", {"XDG_DATA_HOME": str(self.root), "NO_COLOR": "1"}):
            self.store = Store(self.root / "yoke.db")
            self.session = Session.new(str(self.root))
            self.state = ShellState(
                store=self.store,
                registry=Registry(self.store),
                session=self.session,
                session_path=self.root / f"{self.session.id}.json",
                connection=Connection(base_url=DEFAULT_BASE_URL),
                gate=ScriptedGate([]),
                models_fn=lambda *_: [],
            )

    def tearDown(self):
        self.temp.cleanup()

    def _capture(self, keys):
        screen = _FakeWindow(keys=keys)
        view = _view(screen)
        self.state.io = view
        frames = []
        original = view.render

        def capture(*args, **kwargs):
            result = original(*args, **kwargs)
            frames.append(_drawn(screen))
            return result

        view.render = capture
        return screen, frames

    def test_riesgo_se_rotula_y_cambia_con_un_gesto_en_z2(self):
        # /tools → agregar: nombre, descripción, riesgo con Enter (elegir).
        screen, frames = self._capture(
            [
                "c", "\n", *"demo", "\n",      # agregar + Nombre en Z3
                curses.KEY_DOWN,
                "\n", *"Una demo", "\n",       # Descripción en Z3
                curses.KEY_DOWN,
                "\n",                           # Riesgo: Lectura → Escritura
                "\x1b", "\x1b",                 # cancelar formulario y cerrar /tools
            ]
        )
        self.assertEqual(dispatch(self.state, "tools"), "ok")
        risk_rows = [
            line for frame in frames for line in frame.split("\n") if "Riesgo" in line
        ]
        self.assertTrue(any("Lectura" in line for line in risk_rows))
        self.assertTrue(any("Escritura" in line for line in risk_rows))
        self.assertTrue(
            any(line.lstrip().startswith("▸") for line in risk_rows),
            "el cursor de Z2 debe señalar el campo Riesgo",
        )
        self.assertFalse(any("[3] Riesgo" in line for line in risk_rows))
        self.assertIsNone(self.store.get_tool("demo"))

    def test_guardar_formulario_muestra_lista_actualizada_y_no_cierra(self):
        screen, frames = self._capture(
            [
                "c",
                "\n", *"demo", "\n",
                curses.KEY_DOWN,
                "\n", *"Una demo", "\n",
                *([curses.KEY_DOWN] * 4),
                "\n",   # [ guardar ]
                "\x1b", # cerrar /tools recién actualizado
            ]
        )
        self.assertEqual(dispatch(self.state, "tools"), "ok")
        tool = self.store.get_tool("demo")
        self.assertEqual(tool.description, "Una demo")
        self.assertEqual(tool.risk, Risk.READ)
        self.assertTrue(any("demo [read]" in f for f in frames))
        self.assertTrue(any("[OK] herramienta agregada: demo" in f for f in frames))

    def test_error_de_validacion_persiste_en_z2_y_bloquea_guardar(self):
        screen, frames = self._capture(
            [
                "c",
                *([curses.KEY_DOWN] * 5), "\n",   # guardar sin nombre ni descripción
                "\x1b",                           # intentar volver? no: cerrar /tools
                "\x1b",
            ]
        )
        self.assertEqual(dispatch(self.state, "tools"), "ok")
        self.assertTrue(any("[WARN] Nombre: obligatorio." in f for f in frames))
        self.assertFalse(any("[OK] herramienta agregada" in f for f in frames))

    def test_effort_y_mode_muestran_etiquetas_legibles_y_aplican_canonico(self):
        screen, frames = self._capture([curses.KEY_DOWN, "\n", "\x1b"])
        outs = []
        orig = self.state.io.out
        self.state.io.out = lambda text="": (outs.append(text), orig(text))
        self.assertEqual(dispatch(self.state, "effort"), "ok")
        self.assertEqual(self.state.connection.reasoning_effort, "low")
        self.assertTrue(any("Bajo" in f for f in frames))
        self.assertTrue(any("[OK] effort: low" in o for o in outs))

        screen2, frames2 = self._capture([curses.KEY_DOWN, "\n", "\x1b"])
        outs2 = []
        orig2 = self.state.io.out
        self.state.io.out = lambda text="": (outs2.append(text), orig2(text))
        self.assertEqual(dispatch(self.state, "mode"), "ok")
        self.assertEqual(self.session.mode, "automatic")
        self.assertTrue(any("Automática" in f for f in frames2))
        self.assertTrue(any("[OK] modo: automatic" in o for o in outs2))

    def test_provider_agregar_usa_campos_de_criterio_compartido(self):
        screen, frames = self._capture(
            [
                "c", "\n",                            # /provider sin filas: barra → agregar
                "\n", *"local", "\n",                 # Nombre (abrir + escribir)
                curses.KEY_DOWN,
                "\n", *"http://localhost:11434/v1", "\n",  # Dirección
                *([curses.KEY_DOWN] * 3), "\n",       # [ guardar ]
                "\x1b",
            ]
        )
        self.assertEqual(dispatch(self.state, "provider"), "ok")
        provider = self.store.get_provider("local")
        self.assertEqual(provider.base_url, "http://localhost:11434/v1")
        self.assertEqual(provider.api_key, "")
        self.assertIsNone(provider.reasoning_effort)
        self.assertTrue(any("Esfuerzo" in f and "Ninguno" in f for f in frames))
        # Z2 no muestra números; el campo se renderiza como fila con viñeta.
        self.assertTrue(any("Esfuerzo" in f for f in frames))
        form_frames = [f for f in frames if "Esfuerzo" in f and "Ninguno" in f]
        self.assertTrue(form_frames)
        self.assertFalse(any("[4] Esfuerzo" in f for f in form_frames))


if __name__ == "__main__":
    unittest.main()
