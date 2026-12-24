import curses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yoke.connection import Connection
from yoke.db import DEFAULT_BASE_URL, Config, Store
from yoke.gate import ScriptedGate, TerminalGate
from yoke.loop import run_turn
from yoke.menus import MENUS, ShellState, dispatch
from yoke.models import Proposal, Risk, ToolManifest
from yoke.registry import Registry
from yoke.session import Session
from yoke.ui import (
    CursesView,
    PlainView,
    SHORTCUTS,
    _LineEdit,
    action_for_title,
    apply_completion,
    cartel_decision,
    completions,
    edit_key,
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
    status_style,
    suggestion_page,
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


class UIhelpersTest(unittest.TestCase):
    def test_tab_completion_only_completes_commands(self):
        self.assertEqual(apply_completion("/to")[0], "/tools")
        self.assertEqual(apply_completion("/")[0], "/")
        self.assertEqual(apply_completion("/", 1)[0], "/config")
        self.assertEqual(apply_completion("/", 2)[0], "/discover")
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

    def test_curses_view_draws_four_zones_and_styles(self):
        screen = _FakeWindow()
        view = _view(screen)
        view.set_status(session="abc", mode="manual", provider="groq", model="m1", cwd="/tmp", turnos=2, herramientas=6)
        view.live("  [RUN] bash: git status", "run")
        view.live("  [DEGRADADO] unsupported: x", "degraded")
        drawn = _drawn(screen)
        self.assertIn("Yoke 0.15.0", drawn)
        self.assertIn("sesión: abc", drawn)
        self.assertIn("turnos: 2", drawn)
        self.assertIn("[RUN] bash: git status", drawn)
        self.assertIn("[DEGRADADO] unsupported: x", drawn)
        self.assertEqual(len(screen.hlines), 2)  # estado | Z2/Z3 (sin contenido en Z2)
        self.assertEqual(screen.hlines, [2, 21])
        self.assertEqual(screen.cells[(22, 0)][0], "> ")

    def test_curses_arrow_keys_select_submenu_option_and_esc_goes_back(self):
        screen = _FakeWindow(keys=[curses.KEY_DOWN, "\n"])
        view = _view(screen)
        view.out("  -- /mode --")
        view.out("  * [ 1 ] manual")
        view.out("    [ 2 ] automatic")
        view.out("  [ volver ]")
        self.assertEqual(view.ask("  > "), "2")
        screen.keys = ["\x1b"]
        self.assertEqual(view.ask("  > "), "volver")

    def test_suggestions_popup_limits_five_scrolls_and_submits_on_enter(self):
        screen = _FakeWindow(keys=["/"] + [curses.KEY_DOWN] * 6 + ["\n"])
        view = _view(screen)
        self.assertEqual(view.read_line("> "), "/memory")
        commands = sorted("/" + name for name in (*MENUS, "quit", "exit"))
        view._suggest_cursor = 6
        view.render(_LineEdit("/"), commands, False)
        drawn = _drawn(screen)
        self.assertIn("comandos 3-7/14", drawn)
        self.assertIn("▸ /memory", drawn)
        visible = [cmd for cmd in commands if f" {cmd}" in drawn]
        self.assertEqual(len(visible), 5)

    def test_suggestions_esc_closes_and_tab_inserts_without_sending(self):
        screen = _FakeWindow(keys=["/", "\x1b", "t", "\t", "\n"])
        view = _view(screen)
        self.assertEqual(view.read_line("> "), "/tools")
        self.assertNotIn("comandos 1-", _drawn(screen))

    def test_volver_is_navigable_with_arrows_and_enter(self):
        screen = _FakeWindow(keys=[curses.KEY_DOWN, curses.KEY_DOWN, curses.KEY_DOWN, "\n"])
        view = _view(screen)
        view.out("  -- /effort --")
        view.out("  actual: low (none = apagado)")
        for index, effort in enumerate(("none", "low", "medium", "high"), 1):
            view.out(f"  {'*' if effort == 'low' else ' '} [ {index} ] {effort}")
        view.out("  [ volver ]")
        view.ask("  > ")
        # Desde * low: 1→medium, 2→high, 3→[ volver ]; Enter vuelve.
        self.assertEqual(screen.keys, [])
        view.render(in_menu=True)
        self.assertIn("▸ [ volver ]", _drawn(screen))
        self.assertNotIn("▸ * [ 2 ] low", _drawn(screen))

    def test_history_panel_truncates_long_lines_and_keeps_prompt_clean(self):
        screen = _FakeWindow(lines=24, cols=80)
        view = _view(screen)
        view.out("  -- /history --")
        view.out("  [1] " + "x" * 400)
        view.out("      - bash {...} => ok :: " + "y" * 400)
        view.out("  [ volver ]")
        view._nav_block = "options"
        view._set_active(True, False, [], [])
        view.render(in_menu=True)
        drawn = _drawn(screen)
        first = next(line for line in drawn.splitlines() if "[1] " in line)
        self.assertEqual(first, "  [1] " + "x" * 69 + "…")
        self.assertIn("▸ [ volver ]", drawn)
        # El prompt y la ayuda quedan en las últimas dos filas, sin texto de historial.
        self.assertEqual(screen.cells[(22, 0)][0], "opción ▸ ")
        self.assertTrue(screen.cells[(23, 0)][0].startswith("↑↓ filas y [ volver ]"))

    def test_panel_page_keys_scroll_long_panels(self):
        screen = _FakeWindow(lines=24, cols=80)
        view = _view(screen)
        view.out("  -- /history --")
        for index in range(1, 31):
            view.out(f"  [{index}] fila {index}")
        view.out("  [ volver ]")
        view.render(in_menu=True)
        self.assertIn("fila 24", _drawn(screen))
        self.assertNotIn("fila 1]", _drawn(screen))
        screen.keys = [curses.KEY_PPAGE]
        view.ask("  > ")
        self.assertIn("fila 19", _drawn(screen))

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

    def test_number_keys_choose_option_or_listed_row(self):
        screen = _FakeWindow(keys=["2"])
        view = _view(screen)
        view.out("  -- /mode --")
        view.out("  * [ 1 ] manual")
        view.out("    [ 2 ] automatic")
        view.out("  [ volver ]")
        self.assertEqual(view.ask("  > "), "2")
        screen = _FakeWindow(keys=["2"])
        view = _view(screen)
        view.out("  -- /tools --")
        view.out("  * [1] git [read]: Estado")
        view.out("    [2] read [read]: Lee")
        self.assertEqual(view.ask("  nombre o número a seleccionar (vacío para volver): "), "2")

    def test_csi_arrow_sequences_work_as_arrow_keys(self):
        screen = _FakeWindow(keys=["\x1b", "[", "B", "\n"])
        view = _view(screen)
        view.out("  -- /mode --")
        view.out("  * [ 1 ] manual")
        view.out("    [ 2 ] automatic")
        view.out("  [ volver ]")
        self.assertEqual(view.ask("  > "), "2")

    def test_curses_tab_cycles_commands_from_slash(self):
        screen = _FakeWindow(keys=["/", "\t", "\t", "\n"])
        view = _view(screen)
        self.assertEqual(view.read_line("> "), "/discover")
        screen.keys = ["/", "\t", "\n"]
        self.assertEqual(view.read_line("> "), "/config")

    def test_numbered_rows_arrows_keep_star_and_enter_selects_row(self):
        screen = _FakeWindow(keys=[curses.KEY_DOWN, "\n"])
        view = _view(screen)
        view.out("  -- /tools --")
        view.out("  * [1] git [read]: Estado")
        view.out("    [2] read [read]: Lee")
        view.out("  * [ 1 ] seleccionar")
        view.out("    [ 2 ] agregar")
        view.out("    [ 3 ] editar")
        view.out("    [ 4 ] eliminar")
        view.out("  [ volver ]")
        self.assertEqual(view.ask("  > "), "seleccionar")
        drawn = _drawn(screen)
        self.assertIn("▸   [2] read", drawn)
        self.assertIn("* [1] git", drawn)  # el * de v0.10 no se mueve
        self.assertEqual(view.ask("  nombre o número a seleccionar (vacío para volver): "), "2")

    def test_delete_cartel_confirm_and_cancel(self):
        panel = [
            "  -- /tools --",
            "  * [1] git [read]: Estado",
            "    [2] read [read]: Lee",
            "  * [ 1 ] seleccionar",
            "    [ 2 ] agregar",
            "    [ 3 ] editar",
            "    [ 4 ] eliminar",
            "  [ volver ]",
        ]
        screen = _FakeWindow(keys=["D", "x", "\n"])
        view = _view(screen)
        for line in panel:
            view.out(line)
        self.assertEqual(view.ask("  > "), "seleccionar")  # canceló el cartel y eligió la fila
        self.assertEqual(view.ask("  nombre o número a seleccionar (vacío para volver): "), "1")
        screen = _FakeWindow(keys=[curses.KEY_DOWN, "D", "\n"])
        view = _view(screen)
        for line in panel:
            view.out(line)
        self.assertEqual(view.ask("  > "), "eliminar")
        self.assertEqual(view.ask("  nombre o número a eliminar (vacío para volver): "), "2")
        view.out("  -- /tools · eliminar --")
        view.out("  * [ 1 ] confirmar")
        self.assertEqual(view.ask("  > "), "confirmar")
        view._delete_cartel = ("/tools", "git", "1")
        view.render()
        self.assertIn("[!] eliminar", _drawn(screen))
        self.assertIn("Enter confirma", _drawn(screen))

    def test_help_panel_shows_shortcuts_and_closes_with_any_key(self):
        screen = _FakeWindow(keys=["?", "x", "\n"])
        view = _view(screen)
        view.out("  -- /mode --")
        view.out("  * [ 1 ] manual")
        view.out("    [ 2 ] automatic")
        view.out("  [ volver ]")
        view._help_open = True
        view.render()
        self.assertIn("atajos", _drawn(screen))
        view._help_open = False
        self.assertEqual(view.ask("  > "), "1")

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
                    "nuevotool",
                    "\n",
                    "descripción nueva",
                    "\n",
                    "\n",  # risk read
                    "\n",  # parameters {}
                    "\n",  # tags []
                ]
            )
            state.io = _view(screen)
            self.assertEqual(dispatch(state, "tools"), "ok")
            self.assertIsNotNone(store.get_tool("nuevotool"))
        finally:
            temp.cleanup()

    def test_zona3_labels_each_role_and_shortcuts_do_not_echo_to_transcript(self):
        self.assertEqual(prompt_role("> "), "prompt")
        self.assertEqual(prompt_role("  > ", True), "menu")
        self.assertEqual(prompt_role("  nombre o número a editar (vacío para volver): "), "pick")
        self.assertEqual(prompt_role("  nombre (vacío para cancelar): "), "field")
        self.assertEqual(prompt_label("prompt"), "> ")
        self.assertEqual(prompt_label("menu"), "opción ▸ ")
        self.assertEqual(prompt_label("field"), "texto: ")
        self.assertEqual(prompt_label("pick"), "número: ")
        self.assertIn("←→ botones", prompt_hint("menu"))

        screen = _FakeWindow(keys=["2"])
        view = _view(screen)
        view.out("  -- /mode --")
        view.out("  * [ 1 ] manual")
        view.out("    [ 2 ] automatic")
        view.out("  [ volver ]")
        self.assertEqual(view.ask("  > "), "2")
        self.assertEqual(screen.cells[(22, 0)][0], "opción ▸ ")
        self.assertNotIn("> 2", "\n".join(t for t, _ in view.transcript))

        screen = _FakeWindow(keys=["c", "x", "\n"])
        view = _view(screen)
        view.out("  -- /tools --")
        view.out("  * [1] git [read]: Estado")
        view.out("  * [ 1 ] seleccionar")
        view.out("    [ 2 ] agregar")
        view.out("    [ 4 ] eliminar")
        view.out("  [ volver ]")
        self.assertEqual(view.ask("  > "), "agregar")
        self.assertEqual(view.ask("  nombre (vacío para cancelar): "), "x")
        transcript = "\n".join(t for t, _ in view.transcript)
        self.assertNotIn("> agregar", transcript)
        self.assertIn("texto: x", transcript)
        screen.keys = ["D", "\x1b"]
        self.assertEqual(view.ask("  > "), "seleccionar")  # canceló el cartel
        self.assertNotIn("> eliminar", "\n".join(t for t, _ in view.transcript))

    def test_zona2_grows_and_shrinks_while_zona3_stays_fixed(self):
        screen = _FakeWindow()
        view = _view(screen)
        view.render()
        self.assertEqual(screen.hlines, [2, 21])
        self.assertEqual(screen.cells[(22, 0)][0], "> ")

        commands = sorted("/" + name for name in (*MENUS, "quit", "exit"))
        view.render(_LineEdit("/"), commands, False)
        self.assertEqual(len(screen.hlines), 3)
        self.assertGreater(screen.hlines[1], 3)
        self.assertEqual(screen.hlines[2], 21)
        self.assertTrue(screen.cells[(22, 0)][0].startswith("> "))

        view.out("  -- /tools --")
        view.out("  * [1] git [read]: Estado")
        view.out("  * [ 1 ] seleccionar")
        view.out("    [ 2 ] agregar")
        view.out("  [ volver ]")
        view._nav_block = "options"
        view._set_active(True, False, [], [(1, "seleccionar", True), (2, "agregar", False)])
        view.render(in_menu=True)
        self.assertEqual(screen.hlines[2], 21)
        self.assertIn("[▸ 1 seleccionar]", _drawn(screen))
        view.panel = []
        view.render()
        self.assertEqual(screen.hlines, [2, 21])

    def test_zona2_buttons_navigate_with_left_right_and_enter(self):
        screen = _FakeWindow(keys=[curses.KEY_RIGHT, "\n"])
        view = _view(screen)
        view.out("  -- /mode --")
        view.out("  * [ 1 ] manual")
        view.out("    [ 2 ] automatic")
        view.out("  [ volver ]")
        self.assertEqual(view.ask("  > "), "2")
        self.assertIn("[▸ 2 automatic]", _drawn(screen))
        screen.keys = [curses.KEY_RIGHT, curses.KEY_RIGHT, "\n"]
        self.assertEqual(view.ask("  > "), "volver")

    def test_panel_scroll_follows_cursor_and_is_not_restarted_per_prompt(self):
        screen = _FakeWindow(lines=24, cols=80)
        view = _view(screen)
        view.out("  -- /history --")
        for index in range(1, 31):
            view.out(f"  [{index}] fila {index}")
        view.out("  [ volver ]")
        screen.keys = [curses.KEY_PPAGE]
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
        view._nav_block = "list"
        view._list_cursor = 0
        screen.keys = [curses.KEY_UP]  # envuelve al último elemento
        view.ask("  > ")
        self.assertGreater(view._panel_scroll, 0)
        self.assertIn("▸ * [30] sesion 30", _drawn(screen))

    def test_discover_results_stay_in_zona2_and_query_clears_it(self):
        screen = _FakeWindow(keys=["x", "\x1b"])
        view = _view(screen)
        view.out("  - git: Estado")
        view.out("  - read: Lee")
        view.out("")
        view.out("  -- /discover --")
        view.out("    [ 1 ] buscar")
        view.out("  [ volver ]")
        view._nav_block = "options"
        view.render(in_menu=True)
        drawn = _drawn(screen)
        self.assertIn("- git: Estado", drawn)
        self.assertIn("- read: Lee", drawn)
        self.assertIn("[▸ 1 buscar]", drawn)
        self.assertEqual(screen.cells[(22, 0)][0], "opción ▸ ")
        frames = []
        original = view.render
        def spy(*args, **kwargs):
            original(*args, **kwargs)
            frames.append(screen.cells.get((22, 0), ("", 0))[0])
        view.render = spy
        self.assertEqual(view.ask("  texto a buscar (vacío para volver): "), "")
        self.assertIn("texto: ", frames)
        self.assertEqual(view.panel, [])
        self.assertEqual(screen.hlines, [2, 21])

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
        self.assertEqual(help_frame[2], "> ")

        view.render = original
        view._help_open = False
        view._delete_cartel = ("/tools", "mitexto", "7")
        view.render()
        self.assertIn("[!] eliminar", _drawn(screen))
        self.assertEqual(screen.hlines[-1], 21)
        self.assertEqual(screen.cells[(22, 0)][0], "> ")
        view._delete_cartel = None

        proposal = Proposal("bash", {"command": "ls"}, "/tmp", 60, "desc", Risk.EXEC)
        view._overlay = (proposal, 0)
        view.render()
        drawn = _drawn(screen)
        self.assertIn("[RUN] bash: ls", drawn)
        self.assertIn("risk: EXEC", drawn)
        self.assertEqual(screen.hlines[-1], 21)
        self.assertEqual(screen.cells[(22, 0)][0], "> ")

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


if __name__ == "__main__":
    unittest.main()
