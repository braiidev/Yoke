import curses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yoke.cli import _banner, _process_line
from yoke.connection import Connection
from yoke.db import DEFAULT_BASE_URL, Config, Store
from yoke.gate import ScriptedGate, TerminalGate
from yoke.loop import run_turn
from yoke.menus import MENUS, ShellState, dispatch
from yoke.models import Proposal, Risk, ToolManifest, Turno
from yoke.paths import path_completions
from yoke.registry import Registry
from yoke.session import Session
from yoke.ui import (
    CursesView,
    PlainView,
    SHORTCUTS,
    WAITING_FRAMES,
    _LineEdit,
    action_for_title,
    apply_completion,
    cartel_decision,
    completions,
    edit_key,
    focusable_indices,
    has_back,
    is_pick_prompt,
    list_options,
    menu_options,
    overlay_decision,
    panel_title,
    prompt_hint,
    prompt_label,
    prompt_role,
    shortcut_answer,
    should_use_tui,
    status_icon,
    status_style,
    suggestion_page,
    unnumbered,
)


class _FakeWindow:
    def __init__(self, lines: int = 24, cols: int = 80, keys=()) -> None:
        self.lines, self.cols = lines, cols
        self.keys = list(keys)
        self.cells: dict[tuple[int, int], tuple[str, int]] = {}
        self.hlines: list[int] = []
        self.refreshes = 0
        self.encoding = "UTF-8"

    def keypad(self, _flag):
        pass

    def timeout(self, ms):
        self._esc_grace = ms > 0
        self._esc_prefix = False

    def getmaxyx(self):
        return self.lines, self.cols

    def erase(self):
        self.cells.clear()
        self.hlines.clear()

    def addstr(self, y, x, text, attr=0):
        self.cells[(y, x)] = (text, attr)

    def hline(self, y, _x, _ch, _n):
        self.hlines.append(y)

    def refresh(self):
        self.refreshes += 1

    def get_wch(self):
        if getattr(self, "_esc_grace", False):
            if not self.keys or (not getattr(self, "_esc_prefix", False) and self.keys[0] not in ("[", "O")):
                raise curses.error
            ch = self.keys.pop(0)
            if ch in ("[", "O"):
                self._esc_prefix = True
            return ch
        if not self.keys:
            return curses.KEY_ENTER
        return self.keys.pop(0)

    def subwin(self, _h, _w, _y, _x):
        return self


class _FakeClient:
    def __init__(self, selector: str, humanizer: str = "listo") -> None:
        self.selector = selector
        self.humanizer = humanizer

    def chat(self, messages):
        content = messages[0]["content"]
        return self.selector if "Tarea: decidir" in content else self.humanizer


class _CaptureView(PlainView):
    def __init__(self) -> None:
        self.live_lines: list[tuple[str, str]] = []

    def live(self, text: str = "", style: str = "") -> None:
        self.live_lines.append((text, style))


def _drawn(screen: _FakeWindow) -> str:
    return "\n".join(text for text, _ in screen.cells.values())


def _view(screen: _FakeWindow) -> CursesView:
    with mock.patch.dict("os.environ", {"NO_COLOR": "1"}):
        return CursesView(screen)


def _effort_panel(view: CursesView) -> None:
    view.out("  -- /effort --")
    for index, effort in enumerate(("none", "low", "medium", "high"), 1):
        view.out(f"  {'*' if effort == 'low' else ' '} [ {index} ] {effort}")
    view.out("  [ volver ]")


def _tools_panel(view: CursesView, current: str = "read") -> None:
    view.out("  -- /tools --")
    view.out("  7 herramientas en sqlite (predeterminadas: inmutables)")
    for index, name in enumerate(("read", "write"), 1):
        view.out(f"  {'*' if name == current else ' '} [{index}] {name} [read]: Descripción de {name}")
    view.out("  Aviso: una fila nueva solo registra el catálogo; sin handler en yoke/tools.py su ejecución dará error.")
    view.out()
    view.out("  * [ 1 ] seleccionar")
    view.out("    [ 2 ] agregar")
    view.out("    [ 3 ] editar")
    view.out("    [ 4 ] eliminar")
    view.out("  [ volver ]")


class UIhelpersTest(unittest.TestCase):
    def test_tab_completion_only_completes_commands(self):
        self.assertEqual(apply_completion("/to")[0], "/tools")
        self.assertEqual(apply_completion("/")[0], "/")
        self.assertEqual(apply_completion("/", 1)[0], "/cd")
        self.assertEqual(apply_completion("/", 2)[0], "/clear")
        self.assertEqual(apply_completion("/noexiste"), ("/noexiste", []))
        self.assertEqual(apply_completion("/tools foo"), ("/tools foo", []))
        self.assertIn("/history", completions("/h"))

    def test_submenu_options_and_numbered_lists_are_distinct(self):
        panel = [
            "  -- /tools --",
            "  actual: * git",
            "  * [1] git [read]: Estado",
            "    [2] read [read]: Lee",
            "  * [ 1 ] seleccionar",
            "    [ 2 ] agregar",
            "  [ volver ]",
        ]
        self.assertEqual(menu_options(panel), [(1, "seleccionar", True), (2, "agregar", False)])
        self.assertEqual(list_options(panel), [("1", "git [read]: Estado", True), ("2", "read [read]: Lee", False)])
        self.assertEqual(panel_title(panel), "/tools")
        self.assertTrue(has_back(panel))
        provider_panel = ["  -- /provider --", "    * groq  https://api.groq.com/openai/v1  sk-****1234"]
        self.assertEqual(list_options(provider_panel), [("1", "groq", True)])

    def test_unnumbered_rows_and_focusable_indices(self):
        panel = [
            "  -- /tools --",
            "  * [1] git [read]: Estado",
            "    [2] read [read]: Lee",
            "  * [ 1 ] seleccionar",
            "    [ 2 ] agregar",
            "  [ volver ]",
        ]
        self.assertEqual(unnumbered("  * [1] git [read]: Estado"), "  *  - git [read]: Estado")
        self.assertEqual(unnumbered("  * [ 2 ] low"), "  *  - low")
        self.assertEqual(unnumbered("    * groq  https://x"), "  *  - groq https://x")
        self.assertEqual(focusable_indices(panel), [1, 2])  # opciones → barra, lista → vertical
        effort = ["  -- /effort --", "  * [ 1 ] low", "  [ volver ]"]
        self.assertEqual(focusable_indices(effort), [1])

    def test_suggestion_page_scrolls_five_at_a_time(self):
        items = [f"/cmd{i}" for i in range(14)]
        self.assertEqual(suggestion_page(items, 0), (0, 5))
        self.assertEqual(suggestion_page(items, 4), (0, 5))
        self.assertEqual(suggestion_page(items, 6), (2, 7))
        self.assertEqual(suggestion_page(items, 13), (9, 14))

    def test_normalized_shortcuts_and_cartel(self):
        labels = ["seleccionar", "agregar", "editar", "eliminar"]
        self.assertEqual(shortcut_answer("c", labels, None), ("agregar", None))
        self.assertEqual(shortcut_answer("e", labels, "3"), ("editar", "3"))
        self.assertIsNone(shortcut_answer("s", labels, "3"))  # Enter clásico, no atajo s
        self.assertIsNone(shortcut_answer("D", labels, "3"))  # D abre cartel
        self.assertEqual(action_for_title(labels), "seleccionar")
        self.assertEqual(action_for_title(["abrir", "eliminar"]), "abrir")
        self.assertIsNone(action_for_title(["buscar"]))
        self.assertTrue(is_pick_prompt("  nombre o número a eliminar (vacío para volver): "))
        self.assertFalse(is_pick_prompt("  nombre (vacío para cancelar): "))
        self.assertEqual(cartel_decision("\n"), "confirm")
        self.assertEqual(cartel_decision("x"), "cancel")
        self.assertEqual(cartel_decision("\x1b"), "cancel")
        self.assertIsNone(cartel_decision(curses.KEY_RESIZE))
        self.assertIn("D eliminar", " ".join(" ".join(row) for row in SHORTCUTS))
        self.assertNotIn("1-9", " ".join(" ".join(row) for row in SHORTCUTS))

    def test_status_style_and_overlay_keys(self):
        self.assertEqual(status_style("  [RUN] bash: git status"), "run")
        self.assertEqual(status_style("  [OK]  ok"), "ok")
        self.assertEqual(status_style("  [ERROR] falló"), "error")
        self.assertEqual(status_style("  [CANCEL] bash: x"), "cancel")
        self.assertEqual(status_style("  [DEGRADADO] unsupported: x"), "degraded")
        self.assertEqual(overlay_decision("o", 0), ("once", 0))
        self.assertEqual(overlay_decision("a", 0), ("always", 0))
        self.assertEqual(overlay_decision("c", 0), ("cancel", 0))
        self.assertEqual(overlay_decision("\x1b", 0), ("cancel", 0))
        self.assertEqual(overlay_decision(curses.KEY_RIGHT, 0), (None, 1))
        self.assertEqual(overlay_decision(curses.KEY_LEFT, 0), (None, 2))
        self.assertEqual(overlay_decision(curses.KEY_DOWN, 0), (None, 0))
        self.assertEqual(overlay_decision("\n", 1), ("always", 1))

    def test_line_edit_history_and_cursor(self):
        edit = _LineEdit()
        history = ["primera", "segunda"]
        self.assertTrue(edit_key(curses.KEY_UP, edit, history))
        self.assertEqual(edit.buffer, "segunda")
        self.assertTrue(edit_key(curses.KEY_LEFT, edit, history))
        self.assertTrue(edit_key(curses.KEY_END, edit, history))
        self.assertTrue(edit_key("x", edit, history))
        self.assertEqual(edit.buffer, "segundax")

    def test_plain_selection_respects_environment(self):
        with mock.patch.dict("os.environ", {"YOKE_UI": "plain"}):
            self.assertFalse(should_use_tui())
        with mock.patch.dict("os.environ", {"YOKE_UI": "", "TERM": "dumb"}):
            self.assertFalse(should_use_tui())


class ViewsTest(unittest.TestCase):
    def test_plain_gate_keeps_v2_confirmation_contract(self):
        proposal = Proposal("bash", {"command": "ls"}, "/tmp", 60, "desc", Risk.EXEC)
        with mock.patch("builtins.print") as printed:
            with mock.patch("builtins.input", return_value="a"):
                decision = TerminalGate(PlainView()).confirm(proposal)
        self.assertEqual(decision, "always")
        lines = [str(c.args[0]) if c.args else "" for c in printed.call_args_list]
        self.assertIn("      [ once ]  [ always ]  [ cancel ]", lines)

    def test_plain_waiting_is_noop_without_output(self):
        view = PlainView()
        with mock.patch("builtins.print") as printed:
            view.waiting("Pensando")
            view.waiting(None)
        printed.assert_not_called()

    def test_waiting_line_is_transient_in_z2_and_cycles_loader_frames(self):
        screen = _FakeWindow()
        view = _view(screen)
        view.out("  -- /session --")
        view.out("  path        : /tmp")
        view.out("  [ volver ]")
        with mock.patch("yoke.ui.threading.Thread"):
            view.waiting("Pensando")
        self.assertIn("Pensando.", _drawn(screen))
        self.assertEqual(view._layout()[3], 1)  # Z2 de una fila
        frames = []
        for _ in range(4):
            view._waiting_frame = (view._waiting_frame + 1) % len(WAITING_FRAMES)
            view.render()
            frames.append(screen.cells[(20, 1)][0])
        self.assertEqual(
            frames,
            ["Pensando..", "Pensando...", "Pensando.", "Pensando.."],
        )
        with mock.patch("yoke.ui.threading.Thread"):
            view.waiting(None)
        drawn = _drawn(screen)
        self.assertNotIn("Pensando", drawn)
        self.assertIn("path        : /tmp", drawn)
        self.assertIn("[ volver ]", drawn)

    def test_waiting_loop_advances_frame_until_stopped(self):
        screen = _FakeWindow()
        view = _view(screen)
        view._waiting_label = "Trabajando"
        calls = []

        class _Stop:
            def wait(self, interval):
                calls.append(interval)
                return len(calls) > 1

            def is_set(self):
                return False

        stop = _Stop()
        view._waiting_stop = stop
        view._waiting_loop(stop)
        self.assertEqual(len(calls), 2)
        self.assertIn("Trabajando..", _drawn(screen))

    def test_curses_view_draws_four_zones_and_styles(self):
        screen = _FakeWindow()
        view = _view(screen)
        view.set_status(session="abc", mode="manual", provider="groq", model="m1", path="/tmp", turnos=2, herramientas=6)
        view.live("  [RUN] bash: git status", "run")
        view.live("  [DEGRADADO] unsupported: x", "degraded")
        drawn = _drawn(screen)
        self.assertIn("Yoke v0.15.0", drawn)
        self.assertIn("sesión: abc", drawn)
        self.assertIn("groq: m1", drawn)
        self.assertIn("path: /tmp | turnos: 2", drawn)
        self.assertNotIn("modo:", screen.cells[(0, 0)][0])
        self.assertNotIn("herramientas:", _drawn(screen))
        self.assertIn("[RUN] bash: git status", drawn)
        self.assertIn("[DEGRADADO] unsupported: x", drawn)
        self.assertEqual(len(screen.hlines), 2)  # estado | Z2/Z3 (sin contenido en Z2)
        self.assertEqual(screen.hlines, [1, 21])
        self.assertEqual(screen.cells[(22, 0)][0], "[manual] > ")

    def test_effort_shows_bullets_without_numbers_and_enter_applies_option(self):
        screen = _FakeWindow(keys=[curses.KEY_DOWN, "\n"])
        view = _view(screen)
        _effort_panel(view)
        self.assertEqual(view.ask("  > "), "medium")
        drawn = _drawn(screen)
        self.assertIn("▸   - medium", drawn)
        self.assertIn("  *  - low", drawn)
        self.assertIn("[ volver ]", drawn)
        self.assertNotIn("[ 1 ]", drawn)
        self.assertNotIn("[1 none]", drawn)
        self.assertEqual(drawn.count("[ volver ]"), 1)

    def test_volver_is_navigable_with_arrows_and_enter(self):
        screen = _FakeWindow(keys=[curses.KEY_DOWN, curses.KEY_DOWN, curses.KEY_DOWN, "\n"])
        view = _view(screen)
        _effort_panel(view)
        self.assertEqual(view.ask("  > "), "volver")
        self.assertEqual(screen.keys, [])
        screen.keys = ["\x1b"]
        self.assertEqual(view.ask("  > "), "volver")

    def test_down_from_last_row_enters_action_bar_and_up_returns_to_list(self):
        screen = _FakeWindow(keys=[curses.KEY_DOWN, "\n"])
        view = _view(screen)
        _tools_panel(view)
        # Cursor arranca en * read; una bajada llega a write y otra a [agregar].
        screen.keys = [curses.KEY_DOWN, curses.KEY_DOWN, "\n"]
        self.assertEqual(view.ask("  > "), "agregar")
        drawn = _drawn(screen)
        self.assertIn("[▸agregar]", drawn)
        self.assertNotIn("▸   - write", drawn)

        # Desde [agregar], ↑ vuelve a la última fila de la lista.
        screen = _FakeWindow(keys=[curses.KEY_DOWN, curses.KEY_DOWN, curses.KEY_UP, "\x1b"])
        view = _view(screen)
        _tools_panel(view)
        self.assertEqual(view.ask("  > "), "volver")
        self.assertIn("▸   - write", _drawn(screen))

    def test_enter_on_row_selects_and_switches_to_contextual_actions(self):
        # v0.20: Enter en fila selecciona y mueve foco al primer botón de la barra.
        # v0.21: agregar/crear/ingresar/Nueva siguen visibles con fila seleccionada.
        screen = _FakeWindow(keys=["\n", "\n"])
        view = _view(screen)
        _tools_panel(view)
        self.assertEqual(view.ask("  > "), "seleccionar")
        self.assertEqual(view._preselect, "1")
        drawn = _drawn(screen)
        self.assertIn("[▸ver] [agregar] [editar] [eliminar]  [ volver ]", drawn)
        self.assertNotIn("[1 seleccionar]", drawn)
        self.assertNotIn("[1] read", drawn)
        self.assertEqual(drawn.count("- read [read]"), 1)

    def test_row_shortcuts_c_e_D_act_on_cursor_row(self):
        screen = _FakeWindow(keys=[curses.KEY_DOWN, "e"])
        view = _view(screen)
        _tools_panel(view)
        self.assertEqual(view.ask("  > "), "editar")
        self.assertEqual(view._preselect, "2")

        screen = _FakeWindow(keys=["c"])
        view = _view(screen)
        _tools_panel(view)
        self.assertEqual(view.ask("  > "), "agregar")

        screen = _FakeWindow(keys=[curses.KEY_DOWN, "D", "\n"])
        view = _view(screen)
        _tools_panel(view)
        self.assertEqual(view.ask("  > "), "eliminar")
        self.assertEqual(view.ask("  nombre o número a eliminar (vacío para volver): "), "2")
        view.out("  -- /tools · eliminar --")
        view.out("  * [ 1 ] confirmar")
        self.assertEqual(view.ask("  > "), "confirmar")

        screen = _FakeWindow(keys=["D", "x", "\x1b"])
        view = _view(screen)
        _tools_panel(view)
        self.assertEqual(view.ask("  > "), "volver")
        self.assertIsNone(view._delete_cartel)

    def test_number_keys_do_nothing_in_menus_and_pick_fields(self):
        screen = _FakeWindow(keys=["1", "2", "\x1b"])
        view = _view(screen)
        _effort_panel(view)
        self.assertEqual(view.ask("  > "), "volver")

        screen = _FakeWindow(keys=["7", "\x1b"])
        view = _view(screen)
        _tools_panel(view)
        self.assertEqual(view.ask("  nombre o número a seleccionar (vacío para volver): "), "")

    def test_left_right_cycle_only_action_bar_buttons(self):
        screen = _FakeWindow(keys=[curses.KEY_LEFT, "\n"])
        view = _view(screen)
        _tools_panel(view)
        self.assertEqual(view.ask("  > "), "volver")  # de [agregar] ← a [ volver ]
        screen = _FakeWindow(keys=[curses.KEY_RIGHT, "\n"])
        view = _view(screen)
        _tools_panel(view)
        self.assertEqual(view.ask("  > "), "agregar")

    def test_suggestions_popup_limits_five_scrolls_and_submits_on_enter(self):
        screen = _FakeWindow(keys=["/"] + [curses.KEY_DOWN] * 7 + ["\n"])
        view = _view(screen)
        self.assertEqual(view.read_line("> "), "/history")
        commands = sorted("/" + name for name in (*MENUS, "quit", "exit"))
        view._suggest_cursor = 7
        view.render(_LineEdit("/"), commands, False)
        drawn = _drawn(screen)
        self.assertIn("comandos 4-8/16", drawn)
        self.assertIn("▸ /history", drawn)
        visible = [cmd for cmd in commands if f" {cmd}" in drawn]
        self.assertEqual(len(visible), 5)

    def test_suggestions_esc_closes_and_tab_inserts_without_sending(self):
        screen = _FakeWindow(keys=["/", "\x1b", "t", "\t", "\n"])
        view = _view(screen)
        self.assertEqual(view.read_line("> "), "/tools")
        self.assertNotIn("comandos 1-", _drawn(screen))

    def test_csi_arrow_sequences_work_as_arrow_keys(self):
        screen = _FakeWindow(keys=["\x1b", "[", "B", "\n"])
        view = _view(screen)
        _effort_panel(view)
        self.assertEqual(view.ask("  > "), "medium")

    def test_curses_tab_cycles_commands_from_slash(self):
        screen = _FakeWindow(keys=["/", "\t", "\t", "\n"])
        view = _view(screen)
        self.assertEqual(view.read_line("> "), "/clear")
        screen.keys = ["/", "\t", "\n"]
        self.assertEqual(view.read_line("> "), "/cd")

    def test_history_panel_wraps_long_lines_and_keeps_prompt_clean(self):
        screen = _FakeWindow(lines=24, cols=80)
        view = _view(screen)
        view.out("  -- /history --")
        view.out("  [1] " + "x" * 400)
        view.out("      - bash {...} => ok :: " + "y" * 400)
        view.out("  [ volver ]")
        view.render(in_menu=True)
        drawn = _drawn(screen)
        first = next(line for line in drawn.splitlines() if "x" * 70 in line)
        self.assertEqual(first, "▸   - " + "x" * 70)
        self.assertNotIn("…", drawn)
        self.assertEqual(drawn.count("x"), 400)
        self.assertIn("[ volver ]", drawn)
        self.assertEqual(screen.cells[(22, 0)][0], "seleccioná ▸ ")
        self.assertTrue(screen.cells[(23, 0)][0].startswith("↑↓ filas y barra"))

    def test_panel_wrap_adapts_to_real_width_and_keeps_full_text(self):
        for cols in (60, 100):
            screen = _FakeWindow(lines=24, cols=cols)
            view = _view(screen)
            view.out("  -- /history --")
            view.out("  [1] " + ("palabra * " * 40))
            view.out("  [ volver ]")
            view.render(in_menu=True)
            drawn = _drawn(screen)
            self.assertNotIn("…", drawn)
            self.assertEqual(drawn.count("palabra"), 40)
            rows = view._panel_rows(cols)[0]
            self.assertTrue(all(len(text) <= cols - 4 for text, _, _, _ in rows))
            self.assertGreater(len(rows), 1)
            self.assertTrue(rows[0][2])  # el cursor queda en la primera fila del wrap

    def test_panel_page_keys_scroll_long_panels(self):
        screen = _FakeWindow(lines=24, cols=80)
        view = _view(screen)
        view.out("  -- /history --")
        for index in range(1, 31):
            view.out(f"  [{index}] fila {index}")
        view.out("  [ volver ]")
        view.render(in_menu=True)
        self.assertIn("fila 15", _drawn(screen))
        self.assertNotIn("fila 16", _drawn(screen))
        screen.keys = [curses.KEY_NPAGE]
        view.ask("  > ")
        self.assertIn("fila 19", _drawn(screen))
        self.assertNotIn("▸   - fila 1\n", _drawn(screen))

    def test_curses_hides_terminal_cursor(self):
        with mock.patch("yoke.ui.curses.curs_set") as curs_set:
            _view(_FakeWindow())
        curs_set.assert_called_once_with(0)

    def test_effort_option_returns_to_prompt_after_applying(self):
        temp = tempfile.TemporaryDirectory()
        try:
            root = Path(temp.name)
            store = Store(root / "yoke.db")
            store.save_config(Config(reasoning_effort="low", api_key="sk-test", model="m1"))
            session = Session.new(str(root))
            connection = Connection(base_url=DEFAULT_BASE_URL, reasoning_effort="low")
            screen = _FakeWindow(keys=[curses.KEY_DOWN, "\n"])  # de low → medium
            view = _view(screen)
            state = ShellState(
                store=store,
                registry=Registry(store),
                session=session,
                session_path=root / "session.json",
                connection=connection,
                gate=ScriptedGate([]),
                io=view,
                models_fn=lambda *_: [],
            )
            self.assertEqual(dispatch(state, "effort"), "ok")
            self.assertEqual(connection.reasoning_effort, "medium")
            self.assertEqual(screen.keys, [])  # cerró sin pedir otra tecla
            self.assertIn("[OK] effort: medium", "\n".join(t for t, _ in view.transcript))
            self.assertEqual(view.panel, [])  # prompt principal limpio
        finally:
            temp.cleanup()

    def test_help_panel_shows_shortcuts_and_closes_with_any_key(self):
        screen = _FakeWindow(keys=["?", "x"])
        view = _view(screen)
        self.assertEqual(view.read_line("> "), "")
        view._help_open = True
        view.render()
        drawn = _drawn(screen)
        self.assertIn("atajos · ↑↓", drawn)
        self.assertNotIn("1-9", drawn)
        view._help_open = False
        screen.keys = ["\n"]
        _effort_panel(view)
        self.assertEqual(view.ask("  > "), "low")

    def test_curses_confirm_overlay_returns_selected_decision(self):
        proposal = Proposal("bash", {"command": "ls"}, "/tmp", 60, "desc", Risk.EXEC)
        screen = _FakeWindow(keys=[curses.KEY_RIGHT, "\n"])
        view = _view(screen)
        self.assertEqual(view.confirm(proposal), "always")
        drawn = _drawn(screen)
        self.assertIn("[RUN] bash: ls", drawn)
        self.assertIn("risk: EXEC", drawn)
        self.assertIn("←→ + enter", drawn)
        screen.keys = ["c"]
        self.assertEqual(view.confirm(proposal), "cancel")

    def test_tools_crud_through_tui_shortcuts_updates_sqlite(self):
        temp = tempfile.TemporaryDirectory()
        try:
            root = Path(temp.name)
            store = Store(root / "yoke.db")
            store.save_tool(
                ToolManifest("mitexto", "texto viejo", {}, Risk.READ, ())
            )
            registry = Registry(store)
            target = [m.name for m in registry.active()].index("mitexto")
            session = Session.new(str(root))
            connection = Connection(base_url=DEFAULT_BASE_URL)
            view = _view(_FakeWindow(keys=[*([curses.KEY_DOWN] * target), "D", "\n"]))
            state = ShellState(
                store=store,
                registry=registry,
                session=session,
                session_path=root / "session.json",
                connection=connection,
                gate=ScriptedGate([]),
                io=view,
                models_fn=lambda *_: [],
            )
            self.assertEqual(dispatch(state, "tools"), "ok")
            self.assertIsNone(store.get_tool("mitexto"))
            screen = _FakeWindow(
                keys=[
                    "c",  # crear/agregar
                    "\n", *"nuevotool", "\n",  # Nombre en Z3
                    curses.KEY_DOWN,
                    "\n", *"descripción nueva", "\n",  # Descripción en Z3
                    *([curses.KEY_DOWN] * 4),  # Riesgo, Parámetros, Etiquetas → barra
                    "\n",  # [ guardar ]
                    "\x1b",  # volver al prompt sin cerrar antes de ver la lista
                ]
            )
            state.io = _view(screen)
            self.assertEqual(dispatch(state, "tools"), "ok")
            self.assertIsNotNone(store.get_tool("nuevotool"))
        finally:
            temp.cleanup()

    def test_zona3_labels_each_role_and_hints_have_no_numbers(self):
        self.assertEqual(prompt_role("> "), "prompt")
        self.assertEqual(prompt_role("  > ", True), "menu")
        self.assertEqual(prompt_role("  nombre o número a editar (vacío para volver): "), "pick")
        self.assertEqual(prompt_role("  nombre (vacío para cancelar): "), "field")
        self.assertEqual(prompt_label("prompt"), "> ")
        self.assertEqual(prompt_label("menu"), "seleccioná ▸ ")
        self.assertEqual(prompt_label("field", prompt="  texto a buscar (vacío para volver): "), "buscar: ")
        self.assertEqual(prompt_label("field", prompt="  nombre (vacío para cancelar): "), "nombre: ")
        self.assertEqual(prompt_label("field", prompt="  dirección (vacío para cancelar): "), "dirección: ")
        self.assertEqual(prompt_label("field", prompt="  clave (Enter = vacía): "), "clave: ")
        self.assertEqual(prompt_label("field", prompt="  esfuerzo [none] (none/low/medium/high): "), "esfuerzo: ")
        self.assertEqual(prompt_label("field", prompt="  riesgo [read] (read/write/exec/net): "), "riesgo: ")
        self.assertEqual(prompt_label("field", prompt="  parámetros JSON (Enter = {}): "), "parámetros: ")
        self.assertEqual(prompt_label("field", prompt="  etiquetas JSON (Enter = []): "), "etiquetas: ")
        self.assertEqual(prompt_label("pick"), "número: ")
        self.assertIn("↑↓ filas y barra", prompt_hint("menu"))
        self.assertNotIn("1-9", prompt_hint("menu"))
        self.assertNotIn("1-9", prompt_hint("pick"))

        screen = _FakeWindow(keys=[curses.KEY_DOWN, "\n"])
        view = _view(screen)
        _effort_panel(view)
        self.assertEqual(view.ask("  > "), "medium")
        self.assertEqual(screen.cells[(22, 0)][0], "seleccioná ▸ ")
        self.assertNotIn("> 2", "\n".join(t for t, _ in view.transcript))

        screen = _FakeWindow(keys=["c", "x", "\n"])
        view = _view(screen)
        _tools_panel(view)
        self.assertEqual(view.ask("  > "), "agregar")
        self.assertEqual(view.ask("  nombre (vacío para cancelar): "), "x")
        transcript = "\n".join(t for t, _ in view.transcript)
        self.assertNotIn("> agregar", transcript)
        # etiqueta contextual según el prompt real (nombre, no "texto")
        self.assertIn("nombre: x", transcript)
        screen.keys = ["D", "\x1b", "\x1b"]
        self.assertEqual(view.ask("  > "), "volver")  # canceló el cartel
        self.assertNotIn("> eliminar", "\n".join(t for t, _ in view.transcript))

    def test_zona2_grows_and_shrinks_while_zona3_stays_fixed(self):
        screen = _FakeWindow()
        view = _view(screen)
        view.render()
        self.assertEqual(screen.hlines, [1, 21])
        self.assertEqual(screen.cells[(22, 0)][0], "[manual] > ")

        commands = sorted("/" + name for name in (*MENUS, "quit", "exit"))
        view.render(_LineEdit("/"), commands, False)
        self.assertEqual(len(screen.hlines), 3)
        self.assertGreater(screen.hlines[1], 2)
        self.assertEqual(screen.hlines[2], 21)
        self.assertTrue(screen.cells[(22, 0)][0].startswith("[manual] > "))

        _tools_panel(view)
        view.render(in_menu=True)
        self.assertEqual(screen.hlines[2], 21)
        self.assertIn("[agregar]  [ volver ]", _drawn(screen))
        view.panel = []
        view.render()
        self.assertEqual(screen.hlines, [1, 21])

    def test_out_does_not_duplicate_lists_or_leak_between_menus(self):
        screen = _FakeWindow()
        view = _view(screen)
        for _ in range(2):
            _tools_panel(view)
        view.render(in_menu=True)
        drawn = _drawn(screen)
        self.assertEqual(drawn.count("- read [read]"), 1)
        self.assertEqual(drawn.count("- write [read]"), 1)
        self.assertEqual(drawn.count("[agregar]"), 1)

        view._prev_title = "/tools"
        _effort_panel(view)
        view.render(in_menu=True)
        drawn = _drawn(screen)
        self.assertNotIn("read [read]", drawn)
        self.assertEqual(drawn.count("[ volver ]"), 1)

    def test_panel_scroll_follows_cursor_and_is_not_restarted_per_prompt(self):
        screen = _FakeWindow(lines=24, cols=80)
        view = _view(screen)
        view.out("  -- /history --")
        for index in range(1, 31):
            view.out(f"  [{index}] fila {index}")
        view.out("  [ volver ]")
        screen.keys = [curses.KEY_NPAGE]
        view.ask("  > ")
        scroll = view._panel_scroll
        self.assertGreater(scroll, 0)
        screen.keys = ["\x1b"]
        view.ask("  > ")
        self.assertEqual(view._panel_scroll, scroll)

        view.panel = []
        view.out("  -- /session --")
        for index in range(1, 31):
            view.out(f"  * [{index}] sesion {index}")
        view.out("  * [ 1 ] abrir")
        view.out("  [ volver ]")
        screen.keys = [curses.KEY_UP, "\x1b"]  # envuelve al último elemento
        view.ask("  > ")
        self.assertGreater(view._panel_scroll, 0)
        self.assertIn("▸ *  - sesion 30", _drawn(screen))

    def test_history_bar_offers_clear_without_duplicate_option_row(self):
        screen = _FakeWindow()
        view = _view(screen)
        view.out("  -- /history --")
        view.out("  Sin turnos en esta sesión.")
        view.out("    [ 1 ] limpiar historial")
        view.out("  [ volver ]")
        view.render(in_menu=True)
        drawn = _drawn(screen)
        self.assertIn("[limpiar historial]", drawn)
        self.assertIn("[ volver ]", drawn)
        self.assertNotIn("[ 1 ] limpiar historial", drawn)

        # Con turnos existentes (filas [n] en Z2) la acción sigue en la barra.
        view.out("  -- /history --")
        view.out("  2 turnos · más reciente arriba ([1] = último turno)")
        view.out("  [1] ultimo")
        view.out("  [2] primero")
        view.out("    [ 1 ] limpiar historial")
        view.out("  [ volver ]")
        view.render(in_menu=True)
        self.assertIn("[limpiar historial]", _drawn(screen))

    def test_narrow_terminal_uses_compact_z3_hint(self):
        screen = _FakeWindow(lines=24, cols=60)
        view = _view(screen)
        view.render()
        hint = screen.cells[(23, 0)][0]
        self.assertTrue(hint.startswith("↑↓ hist · Tab / y rutas · ? · Ctrl+D sale"))
        self.assertLessEqual(len(hint), 59)
        view.render(in_menu=True)
        self.assertTrue(screen.cells[(23, 0)][0].startswith("↑↓ · Enter · c/e/D"))

    def test_discover_results_action_bar_and_ver_detalle(self):
        screen = _FakeWindow(keys=[curses.KEY_LEFT, "\n"])
        view = _view(screen)
        view.out("  - git: Estado")
        view.out("  - read: Lee")
        view.out("")
        view.out("  -- /discover --")
        view.out("    [ 1 ] buscar")
        view.out("  [ volver ]")
        view.render(in_menu=True)
        drawn = _drawn(screen)
        self.assertIn("- git: Estado", drawn)
        self.assertIn("- read: Lee", drawn)
        # v0.21: "(del seleccionado)" era pista de dev, no texto de UI.
        self.assertIn("[ver detalle]", drawn)
        self.assertNotIn("(del seleccionado)", drawn)
        self.assertIn("[▸ volver ]", drawn)
        self.assertNotIn("[ 1 ] buscar", drawn)
        self.assertEqual(view.ask("  > "), "buscar")
        self.assertEqual(view.ask("  texto a buscar (vacío para volver): "), "")
        self.assertEqual(view.panel, [])
        self.assertEqual(screen.hlines, [1, 21])

        screen = _FakeWindow(keys=[curses.KEY_LEFT, curses.KEY_LEFT, "\n"])
        view = _view(screen)
        view.out("  - weather: Ver estado del clima")
        view.out("  -- /discover --")
        view.out("    [ 1 ] buscar")
        view.out("  [ volver ]")
        self.assertEqual(view.ask("  > "), "volver")
        self.assertEqual(view._panel_marker, "weather")
        self.assertEqual(view.read_line("> "), "/tools")
        _tools_panel(view, current="none")
        view.out("    [7] weather [net]: Ver estado del clima")
        view.render(in_menu=True)
        self.assertIn("*  - weather [net]", _drawn(screen))

    def test_session_nueva_and_contextual_abrir(self):
        screen = _FakeWindow(keys=[curses.KEY_DOWN, curses.KEY_DOWN, "\n"])
        view = _view(screen)
        view.out("  -- /session --")
        view.out("  actual: 5104")
        view.out("  sesiones:")
        view.out("  * [1] 5104  turnos: 0")
        view.out("    [2] f664  turnos: 0")
        view.out()
        view.out("  * [ 1 ] abrir")
        view.out("    [ 2 ] eliminar")
        view.out("  [ volver ]")
        view.render(in_menu=True)
        drawn = _drawn(screen)
        self.assertIn("[ Nueva ]  [ volver ]", drawn)
        self.assertIn("▸ *  - 5104", drawn)
        self.assertNotIn("[1] 5104", drawn)
        section = next((attr for text, attr in screen.cells.values() if text.strip() == "sesiones:"), 0)
        self.assertTrue(section & curses.A_UNDERLINE)
        self.assertTrue(section & curses.A_BOLD)
        self.assertEqual(view.ask("  > "), "volver")
        self.assertEqual(view.read_line("> "), "/new")

        # v0.20: Enter en fila selecciona y mueve foco al primer botón; Enter ejecuta.
        screen = _FakeWindow(keys=["\n", "\n"])
        view = _view(screen)
        view.out("  -- /session --")
        view.out("  sesiones:")
        view.out("  * [1] 5104  turnos: 0")
        view.out("    [2] f664  turnos: 0")
        view.out("  * [ 1 ] abrir")
        view.out("    [ 2 ] eliminar")
        view.out("  [ volver ]")
        self.assertEqual(view.ask("  > "), "abrir")
        self.assertEqual(view._preselect, "1")
        # v0.21: Nueva sigue disponible aunque haya fila seleccionada.
        self.assertIn("[▸Abrir] [Renombrar] [ Nueva ] [Eliminar]  [ volver ]", _drawn(screen))

    def test_help_cartel_and_overlay_are_drawn_inside_zona2(self):
        screen = _FakeWindow(keys=["?", "x"])
        view = _view(screen)
        frames = []
        original = view.render

        def spy(*args, **kwargs):
            original(*args, **kwargs)
            frames.append((list(screen.hlines), _drawn(screen), screen.cells.get((22, 0), ("", 0))[0]))

        view.render = spy
        self.assertEqual(view.read_line("> "), "")
        help_frame = next(frame for frame in frames if "atajos · ↑↓" in frame[1])
        self.assertEqual(len(help_frame[0]), 3)
        self.assertEqual(help_frame[0][-1], 21)
        self.assertEqual(help_frame[2], "[manual] > ")

        view.render = original
        view._help_open = False
        view._delete_cartel = ("/tools", "mitexto", "7")
        view.render()
        self.assertIn("[!] eliminar", _drawn(screen))
        self.assertEqual(screen.hlines[-1], 21)
        self.assertEqual(screen.cells[(22, 0)][0], "[manual] > ")
        view._delete_cartel = None

        proposal = Proposal("bash", {"command": "ls"}, "/tmp", 60, "desc", Risk.EXEC)
        view._overlay = (proposal, 0)
        view.render()
        drawn = _drawn(screen)
        self.assertIn("[RUN] bash: ls", drawn)
        self.assertIn("risk: EXEC", drawn)
        self.assertEqual(screen.hlines[-1], 21)
        self.assertEqual(screen.cells[(22, 0)][0], "[manual] > ")

    def test_run_turn_emits_to_injected_view_without_changing_behavior(self):
        temp = tempfile.TemporaryDirectory()
        try:
            root = Path(temp.name)
            store = Store(root / "yoke.db")
            session = Session.new(str(root))
            registry = Registry(store)
            client = _FakeClient(
                json.dumps({"requests": [{"text": "hola", "kind": "unsupported"}]})
            )
            view = _CaptureView()
            answer = run_turn(session, registry, ScriptedGate([]), client, "hola", store=store, view=view)
            self.assertEqual(answer, "No se pudo manejar la petición: hola")
            self.assertEqual(session.turnos[0].degradacion, "unsupported")
            self.assertEqual(view.live_lines[0], ("  [DEGRADADO] unsupported: hola", "degraded"))
        finally:
            temp.cleanup()


    def test_dialogue_styles_notes_and_mode_label_attr(self):
        screen = _FakeWindow(keys=["\n"])
        view = _view(screen)
        view.set_status(mode="automatic")
        view.live("> que herramientas tenés")
        view.live("read, write, edit, search, list y bash", "response")
        view.live("  [INFO] nota informativa", "info")
        view.live("  [WARN] no se pudo cargar", "degraded")
        self.assertEqual(view.transcript[0], ("❯ que herramientas tenés", ""))
        self.assertEqual(
            view.transcript[1],
            ("↳ read, write, edit, search, list y bash", "response"),
        )
        self.assertEqual(view.transcript[2], ("● [INFO] nota informativa", "info"))
        self.assertEqual(view.transcript[3], ("▲ [WARN] no se pudo cargar", "warn"))
        view.render()
        self.assertEqual(screen.cells[(22, 0)][0], "[auto] > ")
        label_attr = screen.cells[(22, 0)][1]
        self.assertTrue(label_attr & curses.A_BOLD)
        self.assertEqual(view._attr("text"), 0)
        self.assertTrue(view._attr("response") & curses.A_DIM)
        self.assertFalse(view._attr("response") & (curses.A_BOLD | curses.A_UNDERLINE))

    def test_show_commands_in_z1_and_transcript_cap(self):
        screen = _FakeWindow()
        view = _view(screen)
        config = Config(show_commands_in_z1=False, transcript_max_lines=2)
        view.set_config(config)
        self.assertEqual(view.read_line("> "), "")
        view.live("[INFO] uno")
        view.live("[INFO] dos")
        view.live("[INFO] tres")
        rows = view._transcript_rows(80)
        self.assertEqual(
            ["".join(text for text, _ in row) for row in rows],
            ["● [INFO] dos", "● [INFO] tres"],
        )

        commands = sorted("/" + name for name in (*MENUS, "quit", "exit"))
        screen2 = _FakeWindow(keys=["/", "\n"])
        hidden = _view(screen2)
        hidden.set_config(Config(show_commands_in_z1=False))
        self.assertTrue(hidden.read_line("> ").startswith("/"))
        self.assertFalse(any("/help" in text for text, _ in hidden.transcript))

        screen3 = _FakeWindow(keys=["/", "\n"])
        shown = _view(screen3)
        shown.set_config(Config(show_commands_in_z1=True))
        shown.read_line("> ")
        self.assertTrue(any(text.endswith("/" + sorted(MENUS)[0]) or "/help" in text for text, _ in shown.transcript))

    def test_suggestions_limit_and_theme_256(self):
        screen = _FakeWindow()
        view = _view(screen)
        view.set_config(Config(suggestions_limit=3))
        commands = sorted("/" + name for name in (*MENUS, "quit", "exit"))
        _height, kind, payload = view._zone2_plan(80, _LineEdit("/"), commands)
        self.assertEqual(kind, "box")
        rows = payload[0]
        self.assertIn("comandos 1-3", rows[0][0])
        view._no_color = False
        view._colors = True
        with mock.patch.object(curses, "COLORS", 256, create=True), mock.patch.object(
            curses, "init_pair"
        ):
            view.set_config(Config(theme="dusk"))
        self.assertEqual(view._effective_theme, "dusk")
        self.assertTrue(view._pairs["info"])


    def test_config_tui_inline_edit_hot_reloads_without_closing(self):
        temp = tempfile.TemporaryDirectory()
        try:
            root = Path(temp.name)
            with mock.patch.dict("os.environ", {"XDG_DATA_HOME": str(root), "NO_COLOR": "1"}):
                store = Store(root / "yoke.db")
                session = Session.new(str(root))
                connection = Connection()
                keys = ["\n", *([curses.KEY_DOWN] * 12), "\n", "\x1b"]
                screen = _FakeWindow(keys=keys)
                view = _view(screen)
                view._no_color = False
                view._colors = True
                with mock.patch.object(curses, "COLORS", 256, create=True), mock.patch.object(
                    curses, "init_pair"
                ):
                    state = ShellState(
                        store=store,
                        registry=Registry(store),
                        session=session,
                        session_path=root / f"{session.id}.json",
                        connection=connection,
                        gate=TerminalGate(view),
                        io=view,
                    )
                    dispatch(state, "config")
                    self.assertEqual(store.get_config().theme, "dusk")
                    self.assertEqual(view._effective_theme, "dusk")
                self.assertIs(store.get_config().show_icons, False)
                self.assertFalse(view.show_icons)
                self.assertIsNone(view._close_after)
                drawn = _drawn(screen)
                self.assertIn("Tema                      : Atardecer", drawn)
                self.assertIn("Iconos en Z1              : No", drawn)
                self.assertNotIn("(en caliente)", drawn)
                self.assertNotIn("show_icons", drawn)
                self.assertNotIn("Ajustes conductuales", drawn)
                self.assertEqual(screen.hlines[0], 1)
        finally:
            temp.cleanup()

    def test_config_tui_inline_steps_and_numeric_field(self):
        temp = tempfile.TemporaryDirectory()
        try:
            root = Path(temp.name)
            with mock.patch.dict("os.environ", {"XDG_DATA_HOME": str(root), "NO_COLOR": "1"}):
                store = Store(root / "yoke.db")
                connection = Connection()
                session = Session.new(str(root))
                # Fila 1: ← de Clásico a Monocromático; fila 9: Enter abre campo;
                # fila 13: → apaga iconos. El cursor queda en la fila editada.
                keys = [
                    curses.KEY_LEFT,
                    *([curses.KEY_DOWN] * 8), "\n", *"45", "\n",
                    *([curses.KEY_DOWN] * 4), curses.KEY_RIGHT,
                    "\x1b",
                ]
                screen = _FakeWindow(keys=keys)
                view = _view(screen)
                frames: list[str] = []
                original_render = view.render

                def capture(*args, **kwargs):
                    frames.append(_drawn(screen))
                    return original_render(*args, **kwargs)

                view.render = capture
                state = ShellState(
                    store=store,
                    registry=Registry(store),
                    session=session,
                    session_path=root / f"{session.id}.json",
                    connection=connection,
                    gate=TerminalGate(view),
                    io=view,
                )
                dispatch(state, "config")
                config = store.get_config()
                self.assertEqual(config.theme, "mono")
                self.assertEqual(config.request_timeout, 45.0)
                self.assertIs(config.show_icons, False)
                drawn = _drawn(screen)
                self.assertTrue(any("1–600" in frame for frame in frames))
                self.assertIn("▸   - Iconos en Z1              : No", drawn)
        finally:
            temp.cleanup()


    def test_greeting_and_dialogue_classes_in_live(self):
        temp = tempfile.TemporaryDirectory()
        try:
            root = Path(temp.name)
            store = Store(root / "yoke.db")
            session = Session.new(str(root))
            registry = Registry(store)
            view = _CaptureView()
            connection = Connection()
            with mock.patch("builtins.print") as printed:
                _banner(session, root / "session.json", view, connection)
            self.assertEqual(
                [str(c.args[0]) for c in printed.call_args_list],
                ["Yoke está listo, ¿que hacemos hoy?"],
            )
            self.assertIn("[INFO] sin conexión", view.live_lines[0][0])
            self.assertEqual(view.live_lines[0][1], "info")
            view.live_lines.clear()
            with mock.patch("yoke.cli.run_turn", return_value="respuesta del modelo"):
                _process_line(
                    session, registry, ScriptedGate([]), None,
                    root / "session.json", "hola", view=view,
                )
            self.assertEqual(
                view.live_lines, [("respuesta del modelo", "response")]
            )
            screen = _FakeWindow(keys=[*"hola", "\n"])
            tui = _view(screen)
            tui.read_line("> ")
            self.assertIn(("❯ hola", ""), tui.transcript)
        finally:
            temp.cleanup()


    def test_status_single_row_truncates_right_block(self):
        screen = _FakeWindow(cols=80)
        view = _view(screen)
        view.set_status(
            session="e2fdad1fe16c", mode="manual", provider="groq",
            model="openai/gpt-oss-20b", path="/data/data/com.termux/files/home/Dev/Yoke",
            turnos=1, herramientas=6,
        )
        view.render()
        left, left_attr = screen.cells[(0, 0)]
        self.assertEqual(
            left, "Yoke v0.15.0 | sesión: e2fdad1fe16c | groq: openai/gpt-oss-20b"
        )
        self.assertTrue(left_attr & curses.A_BOLD)
        right = next(
            text for (y, x), (text, _a) in screen.cells.items()
            if y == 0 and x > len(left)
        )
        self.assertTrue(right.startswith("path: "))
        self.assertTrue(right.endswith("…"))
        self.assertEqual(screen.hlines[0], 1)

        wide = _FakeWindow(cols=140)
        wide_view = _view(wide)
        wide_view.set_status(
            session="e2fdad1fe16c", mode="manual", provider="groq",
            model="openai/gpt-oss-20b", path="/data/data/com.termux/files/home/Dev/Yoke",
            turnos=1, herramientas=6,
        )
        wide_view.render()
        full = "".join(
            text for (y, _x), (text, _a) in sorted(wide.cells.items()) if y == 0
        )
        self.assertIn("path: /data/data/com.termux/files/home/Dev/Yoke | turnos: 1", full)

    def test_icons_toggle_env_and_encoding(self):
        screen = _FakeWindow()
        view = _view(screen)
        self.assertTrue(view._icons_enabled())
        view.live("> pedido")
        view.live("  [RUN] bash: ls", "run")
        view.live("respuesta", "response")
        self.assertEqual(
            view.transcript,
            [
                ("❯ pedido", ""),
                ("▶ [RUN] bash: ls", "run"),
                ("↳ respuesta", "response"),
            ],
        )
        view.render()
        self.assertEqual(screen.cells[(2, 1)][0], "❯ ")
        self.assertEqual(screen.cells[(2, 1)][1], view._attr("info"))
        self.assertEqual(screen.cells[(2, 3)][0], "pedido")
        self.assertEqual(screen.cells[(2, 3)][1], view._attr("text"))

        off = _view(_FakeWindow())
        off.set_config(Config(show_icons=False))
        off.live("> pedido")
        off.live("  [RUN] bash: ls", "run")
        off.live("respuesta", "response")
        self.assertEqual(
            off.transcript,
            [("> pedido", ""), ("  [RUN] bash: ls", "run"), ("respuesta", "response")],
        )
        with mock.patch.dict("os.environ", {"YOKE_ICONS": "off"}):
            env_off = _view(_FakeWindow())
            env_off.set_config(Config(show_icons=True))
            self.assertFalse(env_off.show_icons)
        legacy = _FakeWindow()
        legacy.encoding = "ascii"
        with mock.patch.dict("os.environ", {"NO_COLOR": "1"}):
            legacy_view = CursesView(legacy)
        self.assertFalse(legacy_view._icons_enabled())

    def test_status_icons_cover_all_markers_without_changing_them(self):
        for token in ("run", "ok", "error", "warn", "cancel", "degraded", "info"):
            self.assertTrue(status_icon(token), token)
        self.assertEqual(status_icon("text"), "")
        for tag in ("[RUN]", "[OK]", "[ERROR]", "[WARN]", "[CANCEL]", "[DEGRADADO]", "[INFO]"):
            token = status_style(f"  {tag} detalle")
            self.assertTrue(status_icon(token), tag)

    def test_history_enter_shows_full_pair_in_z2_without_touching_z1(self):
        temp = tempfile.TemporaryDirectory()
        try:
            root = Path(temp.name)
            store = Store(root / "yoke.db")
            session = Session.new(str(root))
            session.turnos = [
                Turno(peticion="primero", resultado="A"),
                Turno(peticion="P" * 260, resultado="R" * 320),
            ]
            screen = _FakeWindow(keys=["\n", "\n", "\x1b"])
            view = _view(screen)
            frames: list[str] = []
            original = view.render

            def capture(*args, **kwargs):
                frames.append("\n".join(view.panel))
                return original(*args, **kwargs)

            view.render = capture
            state = ShellState(
                store=store,
                registry=Registry(store),
                session=session,
                session_path=root / f"{session.id}.json",
                connection=Connection(base_url=DEFAULT_BASE_URL),
                gate=ScriptedGate([]),
                io=view,
                models_fn=lambda *_: [],
            )
            self.assertEqual(dispatch(state, "history"), "ok")
            detail = next(frame for frame in frames if "pareja 1" in frame)
            self.assertIn("pedido      :", detail)
            self.assertIn("respuesta   :", detail)
            self.assertGreaterEqual(detail.count("P"), 260)
            self.assertGreaterEqual(detail.count("R"), 320)
            self.assertNotIn("…", detail)
            self.assertIn("[1] ", frames[-1])
            self.assertIn("[2] ", frames[-1])
            self.assertEqual(view.transcript, [])
        finally:
            temp.cleanup()

    def test_history_pair_detail_wraps_to_real_z2_width(self):
        temp = tempfile.TemporaryDirectory()
        try:
            root = Path(temp.name)
            store = Store(root / "yoke.db")
            session = Session.new(str(root))
            long_text = "palabra " * 80
            session.turnos = [Turno(peticion=long_text, resultado=long_text)]
            max_widths: list[int] = []
            for cols in (60, 120):
                screen = _FakeWindow(lines=24, cols=cols, keys=["\n", "\n", "\x1b"])
                view = _view(screen)
                frames: list[str] = []
                original = view.render

                def capture(*args, **kwargs):
                    frames.append("\n".join(view.panel))
                    return original(*args, **kwargs)

                view.render = capture
                state = ShellState(
                    store=store,
                    registry=Registry(store),
                    session=session,
                    session_path=root / f"{session.id}.json",
                    connection=Connection(base_url=DEFAULT_BASE_URL),
                    gate=ScriptedGate([]),
                    io=view,
                    models_fn=lambda *_: [],
                )
                self.assertEqual(dispatch(state, "history"), "ok")
                detail = next(frame for frame in frames if "pareja 1" in frame)
                lines = [line for line in detail.splitlines() if line.strip()]
                self.assertNotIn("…", detail)
                self.assertEqual(detail.count("palabra"), 160)
                self.assertTrue(all(len(line) <= cols - 4 for line in lines))
                max_widths.append(max(len(line) for line in lines))
            self.assertGreater(max_widths[1], max_widths[0])
        finally:
            temp.cleanup()

    def test_session_renombrar_button_from_tui(self):
        temp = tempfile.TemporaryDirectory()
        try:
            root = Path(temp.name)
            with mock.patch.dict("os.environ", {"XDG_DATA_HOME": str(root), "NO_COLOR": "1"}):
                from yoke.session import default_session_dir

                store = Store(root / "yoke.db")
                session = Session.new(str(root), nombre="viejo")
                session_path = default_session_dir() / f"{session.id}.json"
                session.save(session_path)
                screen = _FakeWindow(
                    keys=[
                        "\n", curses.KEY_RIGHT, "\n",  # [Renombrar]
                        "\n", *"Nuevo nombre", "\n",  # Nombre en Z3
                        curses.KEY_DOWN, "\n",  # [ guardar ]
                        "\x1b",  # salir del submenú tras ver la lista actualizada
                    ]
                )
                view = _view(screen)
                frames: list[str] = []
                original = view.render

                def capture(*args, **kwargs):
                    frames.append(_drawn(screen))
                    return original(*args, **kwargs)

                view.render = capture
                state = ShellState(
                    store=store,
                    registry=Registry(store),
                    session=session,
                    session_path=session_path,
                    connection=Connection(base_url=DEFAULT_BASE_URL),
                    gate=ScriptedGate([]),
                    io=view,
                    models_fn=lambda *_: [],
                )
                self.assertEqual(dispatch(state, "session"), "ok")
                self.assertEqual(session.nombre, "Nuevo nombre")
                self.assertEqual(json.loads(session_path.read_text(encoding="utf-8"))["nombre"], "Nuevo nombre")
                self.assertTrue(any("[Renombrar]" in frame for frame in frames))
        finally:
            temp.cleanup()

    def test_provider_and_tools_show_aligned_spanish_labels_in_z2(self):
        temp = tempfile.TemporaryDirectory()
        try:
            root = Path(temp.name)
            store = Store(root / "yoke.db")
            from yoke.db import Provider
            from yoke.models import Risk

            store.save_provider(Provider("groq", "https://api.groq.com/openai/v1", "sk-1234"))
            store.save_tool(ToolManifest("git", "Estado del repositorio", {}, Risk.READ, ("vcs",)))
            session = Session.new(str(root))
            screen = _FakeWindow(keys=["\x1b"])
            view = _view(screen)
            state = ShellState(
                store=store,
                registry=Registry(store),
                session=session,
                session_path=root / f"{session.id}.json",
                connection=Connection(
                    base_url="https://api.groq.com/openai/v1", api_key="sk-1234"
                ),
                gate=ScriptedGate([]),
                io=view,
                models_fn=lambda *_: [],
            )
            dispatch(state, "provider")
            drawn = _drawn(screen)
            self.assertIn("proveedor: ", drawn)
            self.assertIn("dirección: https://api.groq.com/openai/v1", drawn)
            self.assertIn("clave    : ****1234", drawn)
            self.assertNotIn("base_url", drawn)
            self.assertNotIn("api_key", drawn)

            screen2 = _FakeWindow(keys=["\x1b"])
            view2 = _view(screen2)
            state.io = view2
            dispatch(state, "tools")
            drawn = _drawn(screen2)
            self.assertIn("cantidad: 7", drawn)
            self.assertNotIn("actual:", drawn)
            self.assertNotIn("en sqlite", drawn)
        finally:
            temp.cleanup()


    def test_path_completions_for_cd_and_ruta_fields(self):
        temp = tempfile.TemporaryDirectory()
        try:
            root = Path(temp.name)
            (root / "Dev" / "Yoke").mkdir(parents=True)
            (root / "Docs").mkdir()
            (root / ".oculto").mkdir()
            (root / "nota.txt").write_text("hola", encoding="utf-8")
            base = str(root)
            self.assertEqual(path_completions("", base), ["Dev/", "Docs/", "nota.txt"])
            self.assertEqual(path_completions("D", base), ["Dev/", "Docs/"])
            self.assertEqual(
                path_completions("/cd ", base),
                ["/cd Dev/", "/cd Docs/", "/cd nota.txt"],
            )
            self.assertEqual(path_completions("/cd D", base), ["/cd Dev/", "/cd Docs/"])
            self.assertEqual(path_completions("Dev/", base), ["Dev/Yoke/"])
            self.assertEqual(
                path_completions("..", str(root / "Dev")),
                ["../Dev/", "../Docs/", "../nota.txt"],
            )
            self.assertEqual(path_completions("zzz", base), [])
        finally:
            temp.cleanup()

    def test_curses_tab_completes_cd_argument_and_ruta_field(self):
        temp = tempfile.TemporaryDirectory()
        try:
            root = Path(temp.name)
            (root / "Dev").mkdir()
            (root / "Docs").mkdir()
            screen = _FakeWindow(keys=[*"/cd D", "\t", "\t", "\n"])
            view = _view(screen)
            view.set_status(path=str(root))
            frames: list[str] = []
            original = view.render

            def capture(*args, **kwargs):
                frames.append(_drawn(screen))
                return original(*args, **kwargs)

            view.render = capture
            self.assertEqual(view.read_line("> "), "/cd Docs/")
            self.assertTrue(any("rutas 1-2/2" in frame for frame in frames))

            screen2 = _FakeWindow(keys=[*"D", "\t", "\n"])
            view2 = _view(screen2)
            view2.set_status(path=str(root))
            self.assertEqual(
                view2.ask("  ruta (vacío = path actual, '-' restaura): "), "Dev/"
            )
        finally:
            temp.cleanup()

    def test_transcript_draws_faint_divider_between_petitions(self):
        screen = _FakeWindow(cols=80)
        view = _view(screen)
        view.live("Yoke está listo, ¿que hacemos hoy?")
        view.live("> Ponte modo ingeniería", "")
        view.live("respuesta del modelo", "response")
        view.live("> Otra consulta", "")
        rows = view._transcript_rows(80)
        dividers = [
            (i, text, style)
            for i, row in enumerate(rows)
            for text, style in row
            if set(text) == {"─"}
        ]
        self.assertEqual(dividers, [(3, "─" * 78, "response")])
        self.assertEqual(rows[1], [("❯ Ponte modo ingeniería", "")])
        self.assertEqual(rows[2], [("↳ respuesta del modelo", "response")])
        self.assertEqual(rows[4], [("❯ Otra consulta", "")])
        self.assertEqual(len(view.transcript), 4)  # sin mutar el transcript
        view.render()
        self.assertIn("─" * 78, _drawn(screen))
        view._unicode = False
        self.assertIn([("-" * 78, "response")], view._transcript_rows(80))

    def test_z1_renders_markdown_and_scrolls_long_response(self):
        screen = _FakeWindow(
            lines=14,
            cols=60,
            keys=[curses.KEY_PPAGE, curses.KEY_PPAGE, curses.KEY_NPAGE, curses.KEY_NPAGE, "\x1b"],
        )
        view = _view(screen)
        md = (
            "# Encabezado\n\n**fuerte** y `codigo`\n\n- uno\n- dos\n\n"
            "```\nx = 1\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
            + "texto largo " * 30
        )
        view.live("> consulta", "")
        view.live(md, "response")
        before = list(view.transcript)
        rows = view._transcript_rows(60)
        self.assertGreater(len(rows), 15)
        self.assertTrue(all("\n" not in part for row in rows for part, _ in row))
        self.assertTrue(all(len("".join(t for t, _ in row)) <= 58 for row in rows))
        flat_styles = {style for row in rows for _, style in row}
        for style in ("md_heading", "md_bold", "md_code", "md_list", "md_table"):
            self.assertIn(style, flat_styles)

        frames = []
        original_render = view.render

        def capture(*args, **kwargs):
            original_render(*args, **kwargs)
            frames.append(_drawn(screen))

        view.render = capture
        view.read_line("> ")
        self.assertEqual(view.transcript, before)  # sin mutar el texto original
        self.assertEqual(len(frames), 5)  # inicial + 2 RePg + 2 ReAv
        self.assertNotIn("Encabezado", frames[0])  # arranca al final
        self.assertNotIn("líneas arriba", frames[0])
        self.assertIn("Encabezado", frames[2])  # RePg descubre el inicio
        self.assertIn("fuerte", frames[2])
        self.assertIn("codigo", frames[2])
        self.assertIn("12 líneas arriba", frames[2])
        self.assertIn("texto largo", frames[-1])  # ReAv vuelve al final
        self.assertEqual(view._scroll, 0)

        view.render = original_render
        view.render()
        heading_attr = view._attr("md_heading")
        self.assertTrue(heading_attr & (curses.A_BOLD | curses.A_UNDERLINE))

    def test_markdown_only_applies_to_response_rows(self):
        screen = _FakeWindow(cols=80)
        view = _view(screen)
        view.live("[OK] **texto literal** y `codigo`")
        view.live("**fuerte**", "response")
        rows = view._transcript_rows(80)
        self.assertEqual(rows[0], [("● [OK] **texto literal** y `codigo`", "ok")])
        self.assertIn("md_bold", [style for _, style in rows[1]])

    def test_clear_panel_empties_only_z2(self):
        screen = _FakeWindow(cols=80)
        view = _view(screen)
        view.live("> Ponte modo ingeniería", "")
        view.live("respuesta del modelo", "response")
        view.out("  -- /session --")
        view.out("  path        : /tmp")
        view.out("  [ volver ]")
        view.history.append("/clear")
        before = list(view.transcript)
        before_history = list(view.history)

        view.clear_panel()

        self.assertEqual(view.panel, [])
        self.assertEqual(view.transcript, before)
        self.assertEqual(view.history, before_history)
        self.assertEqual(view._layout()[3], 0)  # Z2 sin filas
        drawn = _drawn(screen)
        self.assertNotIn("-- /session --", drawn)
        self.assertIn("Ponte modo ingeniería", drawn)
        self.assertIn("❯ ", drawn)
        self.assertIn("vista limpia · no elimina historial, solo la vista", drawn)


if __name__ == "__main__":
    unittest.main()
