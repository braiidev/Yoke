"""Vistas de Yoke (v3): plano y TUI curses sobre la misma lógica.

Ninguna vista decide nada: traducen texto/estado a pantalla y teclas a la
misma entrada que antes producía ``print``/``input``. El modo plano es la
referencia de igualdad (salida byte a byte respecto a v2) y el fallback sin
TTY, ``NO_COLOR``, ``YOKE_UI=plain`` o terminal chica.
"""
from __future__ import annotations

import os
import re
import sqlite3
import sys
import textwrap
from dataclasses import dataclass

from . import __version__, menus
from .menus import MenuIO
from .models import Proposal

try:
    import curses
except ImportError:  # pragma: no cover - Windows sin curses
    curses = None  # type: ignore[assignment]

COMMANDS = tuple("/" + name for name in sorted((*menus.MENUS, "quit", "exit")))
_OPTION_RE = re.compile(r"^\s*(\*| ) \[\s+(\d+)\s+\] (.+)$")
_LIST_RE = re.compile(r"^\s*(\*| ) \[(\d+)\] (.+)$")
_PROVIDER_RE = re.compile(r"^    (\*| ) (\S+)\s+(\S+)")
_TITLE_RE = re.compile(r"^\s*-- (.+) --\s*$")
_BACK_RE = re.compile(r"^\s*\[\s*volver\s*\]\s*$")
_RESULT_RE = re.compile(r"^\s*-\s+\S+")
_SECTION_RE = re.compile(r"^\s*[\wÁÉÍÓÚáéíóúñÑ ]{1,24}:\s*$")
_DEGRADADO_RE = re.compile(r"^\s*\[DEGRADADO\]")
_PICK_RE = re.compile(r"^\s*(nombre o número|número o id)")

MAX_SUGGESTIONS = 5
# Submenús que giran alrededor de una entidad seleccionable: sus verbos van en
# la barra de acciones, no como filas verticales (inclusive con lista vacía).
ENTITY_MENUS = frozenset({"/provider", "/model", "/session", "/tools", "/discover"})
SHORTCUTS = (
    ("Zonas", "Status · Z1 transcripción · Z2 dinámica (lista/barra/popup/modal) · Z3 prompt"),
    ("Global", "Esc cancela/vuelve · Enter confirma/envía · ↑↓ navega · sin números"),
    ("Z3 prompt", "> mensaje · opción ▸ menú · texto:/número: campos · ↑↓ historial"),
    ("Z2 lista", "↑↓ filas y barra · Enter selecciona fila o ejecuta botón · ←→ botones"),
    ("Ventanita /", "↑↓/RePg eligen · Enter escribe y envía · Tab solo escribe · Esc cierra"),
    ("Atajos", "c crear/agregar · e editar fila · D eliminar fila · ? atajos · Ctrl+D sale"),
    ("Confirmar", "D: Enter confirma, otra tecla cancela · Riesgo: ←→ o/a/c + Enter"),
)


def prompt_role(prompt: str, menu: bool = False) -> str:
    """Rol de Zona 3: `prompt` principal, `menu` de opciones, `field`/`pick` de carga."""
    if menu or is_menu_prompt(prompt):
        return "menu"
    if is_pick_prompt(prompt):
        return "pick"
    return "field" if prompt.strip() != ">" else "prompt"


def prompt_label(role: str, unicode_ok: bool = True, prompt: str = "") -> str:
    """Rotulación de Zona 3 según el rol activo."""
    if role == "menu":
        return "seleccioná ▸ " if unicode_ok else "selecciona > "
    if role == "pick":
        return "número: " if unicode_ok else "numero: "
    if role == "field":
        p = prompt.lower()
        if "buscar" in p:
            return "buscar: "
        if "nombre" in p:
            return "nombre: "
        if "descrip" in p:
            return "descripción: " if unicode_ok else "descripcion: "
        if "base_url" in p or "url" in p:
            return "url: "
        if "api_key" in p or "key" in p:
            return "api_key: "
        if "modelo" in p or "model" in p or "id" in p:
            return "modelo: "
        if "effort" in p:
            return "effort: "
        if "path" in p or "ruta" in p:
            return "ruta: "
        if "command" in p or "comando" in p:
            return "comando: "
        if "número" in p or "numero" in p:
            return "número: " if unicode_ok else "numero: "
        return "valor: "
    return "> "


def prompt_hint(role: str, unicode_ok: bool = True) -> str:
    """Línea de ayuda fija de Zona 3."""
    hints = {
        "prompt": "↑↓ historial · Tab completa /comandos · ? atajos · Ctrl+D sale",
        "menu": "↑↓ filas y barra · ←→ botones · Enter elige · c/e/D · ? atajos · Esc volver (sin escribir)",
        "pick": "↑↓ fila · Enter confirma · Esc cancela (sin escribir)",
        "field": "Enter confirma · Esc cancela · Ctrl+U limpia",
    }
    text = hints[role]
    return text if unicode_ok else text.replace("↑↓", "arriba/abajo").replace("←→", "izq/der").replace("·", "|")


class TooSmall(Exception):
    """La terminal se achicó por debajo del mínimo de la TUI."""


def completions(prefix: str) -> list[str]:
    """Comandos disponibles que empiezan con `prefix` (sin inventar argumentos)."""
    key = prefix.strip().lower()
    return [name for name in COMMANDS if name.startswith(key)]


def apply_completion(text: str, step: int = 0) -> tuple[str, list[str]]:
    """Aplica Tab sobre `text`; `step` cuenta Tabs consecutivos sin editar.

    Con un único candidato completa directo. Con varios, el primer Tab completa
    el prefijo común (o el primer candidato si ya está completo) y los
    siguientes ciclan. Nunca agrega argumentos.
    """
    if not text.startswith("/"):
        return text, []
    matches = completions(text)
    if not matches:
        return text, []
    if len(matches) == 1:
        return matches[0], matches
    if step <= 0:
        return os.path.commonprefix(matches), matches
    return matches[(step - 1) % len(matches)], matches


def menu_options(panel: list[str]) -> list[tuple[int, str, bool]]:
    """Extrae `(número, etiqueta, marcada)` de las opciones `[ n ]` del submenú."""
    options: list[tuple[int, str, bool]] = []
    for line in panel:
        match = _OPTION_RE.match(line)
        if match:
            options.append((int(match.group(2)), match.group(3), match.group(1) == "*"))
    return options


def list_options(panel: list[str]) -> list[tuple[str, str, bool]]:
    """Extrae `(número, etiqueta, marcada)` de la lista numerada `[n]` del submenú.

    En `/provider` la lista no lleva `[n]`: se numeran las filas en orden para
    que las flechas y el preseleccionado funcionen igual.
    """
    items: list[tuple[str, str, bool]] = []
    for line in panel:
        if _BACK_RE.match(line):
            break
        match = _LIST_RE.match(line)
        if match:
            items.append((match.group(2), match.group(3), match.group(1) == "*"))
    if items:
        return items
    for line in panel:
        if _BACK_RE.match(line):
            break
        match = _PROVIDER_RE.match(line)
        if match:
            items.append((str(len(items) + 1), match.group(2), match.group(1) == "*"))
    return items


def unnumbered(line: str) -> str:
    """Quita `[ n ]` / `[n]` de una línea de menú y deja la viñeta `-`."""
    for pattern in (_OPTION_RE, _LIST_RE):
        match = pattern.match(line)
        if match:
            gap = "  " if match.group(1) == "*" else " "
            return f"  {match.group(1)}{gap}- {match.group(3)}"
    match = _PROVIDER_RE.match(line)
    if match:
        gap = "  " if match.group(1) == "*" else " "
        return f"  {match.group(1)}{gap}- {' '.join(line[5:].split())}"
    return line


def _line_key(line: str) -> str:
    """Clave sin número ni `*` para no repetir filas al repintar un panel."""
    return unnumbered(line).lstrip().lstrip("*").strip()


def show_option_rows(
    title: str, options: list[tuple[int, str, bool]], items: list[tuple[str, str, bool]],
    results: list[str],
) -> bool:
    """Las opciones `[ n ]` solo son filas en elecciones de valor o paneles.

    En submenús de entidad (`/provider`, `/model`, …) los verbos viven en la
    barra de acciones, al igual que en `/session` y `/tools`.
    """
    return bool(options) and not items and not results and title not in ENTITY_MENUS


def focusable_indices(panel: list[str]) -> list[int]:
    """Índices de las filas navegables de Zona 2, en orden de pantalla."""
    items = list_options(panel)
    options = menu_options(panel)
    results = [line for line in panel if _RESULT_RE.match(line)]
    show_options = show_option_rows(panel_title(panel), options, items, results)
    indices: list[int] = []
    for index, line in enumerate(panel):
        if _BACK_RE.match(line) or _TITLE_RE.match(line):
            continue
        if (
            (show_options and _OPTION_RE.match(line))
            or _LIST_RE.match(line)
            or _PROVIDER_RE.match(line)
            or (results and _RESULT_RE.match(line))
        ):
            indices.append(index)
    return indices


def row_marker(panel: list[str], raw_index: int) -> str | None:
    """Número lógico (sin mostrar) de la fila navegable en `raw_index`."""
    line = panel[raw_index]
    listed_or_option = _LIST_RE.match(line) or _OPTION_RE.match(line)
    if listed_or_option:
        return listed_or_option.group(2)
    if _PROVIDER_RE.match(line):
        return str(sum(1 for prev in panel[:raw_index] if _PROVIDER_RE.match(prev)) + 1)
    return None


def panel_title(panel: list[str]) -> str:
    for line in panel:
        match = _TITLE_RE.match(line)
        if match:
            return match.group(1).strip()
    return ""


def suggestion_page(items: list[str], cursor: int, size: int = MAX_SUGGESTIONS) -> tuple[int, int]:
    """Ventana visible de sugerencias: `(inicio, fin)` para un cursor dado."""
    if not items:
        return 0, 0
    size = max(1, size)
    start = max(0, min(cursor - size + 1, len(items) - size))
    return start, min(len(items), start + size)


def has_back(panel: list[str]) -> bool:
    return any(_BACK_RE.match(line) for line in panel)


def is_menu_prompt(prompt: str) -> bool:
    """True para el prompt de opciones de `_menu` (`  > `), no para `> ` principal."""
    return prompt.startswith(" ") and prompt.strip() == ">"


def is_pick_prompt(prompt: str) -> bool:
    """True si el prompt pide `nombre o número` / `número o id` de una lista."""
    return bool(_PICK_RE.match(prompt))


def action_for_title(labels: list[str]) -> str | None:
    """Acción por defecto al elegir una fila de la lista con Enter."""
    for action in ("abrir", "seleccionar"):
        if action in labels:
            return action
    return None


def shortcut_answer(
    key: str, labels: list[str], marker: str | None
) -> tuple[str, str | None] | None:
    """Traduce un atajo de una tecla a `(respuesta, preseleccionado)` para `_menu`."""
    if key == "c":
        for action in ("agregar", "crear"):
            if action in labels:
                return action, None
    if marker and key == "e" and "editar" in labels:
        return "editar", marker
    return None


def cartel_decision(key: object) -> str | None:
    """Confirmación del cartel de `D`: Enter confirma, cualquier otra tecla cancela."""
    if curses is not None and key == curses.KEY_RESIZE:
        return None
    if key in ("\n", "\r") or (curses is not None and key == curses.KEY_ENTER):
        return "confirm"
    return "cancel"


def status_style(text: str) -> str:
    """Estilo de una línea de la vista en vivo, por su marcador."""
    stripped = text.lstrip()
    if stripped.startswith("[RUN]"):
        return "run"
    if stripped.startswith("[OK]"):
        return "ok"
    if stripped.startswith("[ERROR]"):
        return "error"
    if stripped.startswith("[CANCEL]"):
        return "cancel"
    if _DEGRADADO_RE.match(stripped):
        return "degraded"
    return ""


def overlay_decision(key: object, index: int) -> tuple[str | None, int]:
    """Traduce una tecla del overlay de confirmación; no toca la puerta."""
    if key in ("o", "O"):
        return "once", index
    if key in ("a", "A"):
        return "always", index
    if key in ("c", "C"):
        return "cancel", index
    if key in ("\x1b", "\x03"):
        return "cancel", index
    if key in ("\n", "\r", "enter") or (curses is not None and key == curses.KEY_ENTER):
        return ("once", "always", "cancel")[index], index
    if curses is not None:
        if key == curses.KEY_LEFT:
            return None, (index - 1) % 3
        if key == curses.KEY_RIGHT:
            return None, (index + 1) % 3
        if key == curses.KEY_RESIZE:
            return None, index
    if key in ("left", "right"):
        step = -1 if key == "left" else 1
        return None, (index + step) % 3
    return None, index


@dataclass
class _LineEdit:
    buffer: str = ""
    cursor: int = 0
    history: int | None = None
    draft: str = ""
    completion_base: str = ""


def edit_key(key: object, edit: _LineEdit, history: list[str]) -> bool:
    """Aplica una tecla de edición al buffer. Devuelve False si no la consumió."""
    if curses is not None:
        if key == curses.KEY_LEFT:
            edit.cursor = max(0, edit.cursor - 1)
            return True
        if key == curses.KEY_RIGHT:
            edit.cursor = min(len(edit.buffer), edit.cursor + 1)
            return True
        if key == curses.KEY_HOME or key == "\x01":
            edit.cursor = 0
            return True
        if key == curses.KEY_END or key == "\x05":
            edit.cursor = len(edit.buffer)
            return True
        if key == curses.KEY_BACKSPACE or key == "\x7f" or key == "\x08":
            if edit.cursor > 0:
                edit.buffer = edit.buffer[: edit.cursor - 1] + edit.buffer[edit.cursor :]
                edit.cursor -= 1
            return True
        if key == curses.KEY_DC:
            if edit.cursor < len(edit.buffer):
                edit.buffer = edit.buffer[: edit.cursor] + edit.buffer[edit.cursor + 1 :]
            return True
        if key == curses.KEY_UP or key == curses.KEY_DOWN:
            if not history:
                return True
            if key == curses.KEY_UP:
                if edit.history is None:
                    edit.draft = edit.buffer
                    edit.history = len(history) - 1
                elif edit.history > 0:
                    edit.history -= 1
                else:
                    # ya está en el más antiguo
                    edit.buffer = history[edit.history]
                    edit.cursor = len(edit.buffer)
                    return True
                edit.buffer = history[edit.history]
                edit.cursor = len(edit.buffer)
                return True
            # DOWN
            if edit.history is None:
                return True
            if edit.history < len(history) - 1:
                edit.history += 1
                edit.buffer = history[edit.history]
                edit.cursor = len(edit.buffer)
            else:
                # bajar más allá del último: restaurar borrador (prompt vacío/sucio original)
                edit.history = None
                edit.buffer = edit.draft
                edit.cursor = len(edit.buffer)
            return True
    if key == "\x15":  # Ctrl+U
        edit.buffer = ""
        edit.cursor = 0
        return True
    if isinstance(key, str) and key.isprintable():
        edit.buffer = edit.buffer[: edit.cursor] + key + edit.buffer[edit.cursor :]
        edit.cursor += 1
        return True
    return False


def should_use_tui() -> bool:
    """Solo TUI con TTY interactivo, TERM útil, sin «plain» y pantalla mínima."""
    if curses is None:
        return False
    if os.environ.get("YOKE_UI", "").lower() == "plain":
        return False
    if os.environ.get("TERM", "") in ("", "dumb"):
        return False
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    try:
        screen = curses.initscr()
        try:
            lines, cols = screen.getmaxyx()
        finally:
            curses.endwin()
    except Exception:
        return False
    return lines >= 12 and cols >= 60


def run_tui(fn):
    """Ejecuta `fn(CursesView)` en un terminal curses; devuelve su resultado.

    Si la terminal se achica por debajo del mínimo, limpia y devuelve None para
    que el llamador reanude en modo plano con el mismo estado.
    """
    if curses is None:
        return None
    if hasattr(curses, "set_escdelay"):
        curses.set_escdelay(25)  # Esc no espera 1s ni se come la tecla siguiente
    try:
        return curses.wrapper(lambda stdscr: fn(CursesView(stdscr)))
    except TooSmall:
        return None


class PlainView(MenuIO):
    """Modo plano: salida textual idéntica a v2, sin ANSI."""

    def live(self, text: str = "", style: str = "") -> None:
        print(text)

    def banner(self, lines: list[str]) -> None:
        for line in lines:
            print(line)

    def read_line(self, prompt: str = "> ") -> str:
        return input(prompt)

    def confirm(self, proposal: Proposal) -> str:
        print()
        print("  [!] riesgo alto - confirmar ejecución")
        print(f"      cwd: {proposal.cwd}")
        print()
        print("      [ once ]  [ always ]  [ cancel ]")
        print()
        try:
            answer = input("  > ").strip().lower()
        except EOFError:
            return "cancel"
        if answer in {"always", "a", "siempre"}:
            return "always"
        if answer in {"once", "o", "una", "s", "si", "sí", "y", "yes"}:
            return "once"
        return "cancel"

    def set_status(self, **_kwargs) -> None:
        pass

    def refresh(self) -> None:
        pass


class CursesView(MenuIO):
    """TUI de 4 zonas: Status, Z1 transcripción, Z2 dinámica y Z3 prompt.

    Status (2 filas + separador) y Z3 (prompt rotulado + ayuda) son fijas. Z2,
    entre Z1 y Z3, es la única que crece o se achica con su contenido: panel y
    botones CRUD, ventanita de `/comandos`, cartel de eliminar, modal de riesgo
    y panel de atajos. Z3 jamás se reutiliza para elegir opciones; los campos
    de carga se rotulan `texto:` / `número:`. Todo se traduce a la misma
    entrada textual que recibía `input`, sin tocar lógica ni modo plano.
    """

    def __init__(self, stdscr) -> None:
        self._stdscr = stdscr
        stdscr.keypad(True)
        if curses is not None:
            try:
                curses.curs_set(0)  # sin cursor de bloque en ninguna zona ni modal
            except curses.error:
                pass
        self._unicode = self._detect_unicode()
        self._colors = False
        self._pairs: dict[str, int] = {}
        if curses is not None and not os.environ.get("NO_COLOR"):
            try:
                if curses.has_colors():
                    curses.start_color()
                    curses.use_default_colors()
                    self._init_colors()
                    self._colors = True
            except curses.error:
                self._colors = False
        self.transcript: list[tuple[str, str]] = []
        self.panel: list[str] = []
        self.history: list[str] = []
        self._ask_history: list[str] = []
        self._persist_prompt_history = None  # callable(str) -> None, inyectado por cli
        self._history_warned = False
        self._scroll = 0
        self._suggest_cursor = 0
        self._suggest_dismissed = False
        self._list_cursor = 0
        self._bar_cursor = 0
        self._in_bar = False
        self._selected_marker: str | None = None
        self._detail_marker: str | None = None
        self._panel_marker: str | None = None
        self._pending_command: str | None = None
        self._panel_scroll = 0
        self._close_after: str | None = None
        self._last_ok: str | None = None
        self._completion_step = 0
        self._preselect: str | None = None
        self._auto_confirm_delete = False
        self._delete_cartel: tuple[str, str, str] | None = None
        self._help_open = False
        self._help_scroll = 0
        self._prev_title = ""
        self._role = "prompt"
        self._subaction: str | None = None
        self._command: str | None = None
        self._context_hint: str | None = None
        self._panel_hidden = False
        self._should_follow = False
        self.status: dict[str, str] = {}
        self._overlay: tuple[Proposal, int] | None = None

    def _detect_unicode(self) -> bool:
        try:
            encoding = (getattr(self._stdscr, "encoding", "") or "").lower()
            return "utf" in encoding or "unicode" in encoding
        except Exception:
            return False

    def _init_colors(self) -> None:
        palette = {
            "ok": curses.COLOR_GREEN,
            "error": curses.COLOR_RED,
            "cancel": curses.COLOR_YELLOW,
            "degraded": curses.COLOR_MAGENTA,
            "run": curses.COLOR_CYAN,
            "muted": curses.COLOR_BLUE,
        }
        for index, (name, color) in enumerate(palette.items(), 1):
            try:
                curses.init_pair(index, color, -1)
                self._pairs[name] = curses.color_pair(index)
            except curses.error:
                pass

    def _attr(self, style: str, bold: bool = False) -> int:
        if curses is None:
            return 0
        attr = self._pairs.get(style, 0) if self._colors else 0
        if bold:
            attr |= curses.A_BOLD
        return attr

    def _cursor(self) -> str:
        return "▸" if self._unicode else ">"

    def _hint(self, text: str) -> str:
        return text if self._unicode else text.replace("↑↓", "arriba/abajo").replace("·", "|")

    def _put(self, y: int, x: int, text: str, attr: int = 0) -> None:
        lines, cols = self._stdscr.getmaxyx()
        if y < 0 or y >= lines or x < 0 or x >= cols:
            return
        if not text:
            return
        try:
            self._stdscr.addstr(y, x, text[: cols - x - 1], attr)
        except (curses.error, UnicodeEncodeError):
            pass

    def _hline(self, y: int) -> None:
        lines, cols = self._stdscr.getmaxyx()
        if y < 0 or y >= lines or curses is None:
            return
        try:
            self._stdscr.hline(y, 0, getattr(curses, "ACS_HLINE", 45), max(0, cols - 1))
        except curses.error:
            self._put(y, 0, "-" * max(0, cols - 1))

    def _transcript_rows(self, cols: int) -> list[tuple[str, str]]:
        width = max(1, cols - 2)
        rows: list[tuple[str, str]] = []
        for text, style in self.transcript:
            if not text:
                rows.append(("", style))
                continue
            wrapped = textwrap.wrap(
                text, width=width, replace_whitespace=False, drop_whitespace=False
            ) or [""]
            for index, part in enumerate(wrapped):
                rows.append((part if index == 0 else "  " + part.lstrip(), style))
        return rows

    def _contextual_actions(
        self, title: str, options: list[tuple[int, str, bool]], items: list[tuple[str, str, bool]]
    ) -> list[tuple[str, str, str]]:
        """Única barra de acciones al pie: `(etiqueta, comando, nota)` sin números."""
        labels = {label.lower() for _, label, _ in options}
        # options son (número, etiqueta, marcada): el comando es la etiqueta.
        def _opt_cmd(wanted: set[str]) -> str | None:
            for _, label, _ in options:
                if label.lower() in wanted:
                    return label.lower()
            return None

        if title == "/discover":
            return [
                ("ver detalle", "__detail__", ""),
                ("buscar", "buscar", ""),
                ("volver", "volver", ""),
            ]
        if items and self._selected_marker is not None:
            actions: list[tuple[str, str, str]] = []
            if title == "/session":
                actions.append(("Abrir", "abrir", ""))
                actions.append(("Nueva", "__new__", ""))
            elif title == "/tools":
                actions.append(("ver", "seleccionar", ""))
            elif "seleccionar" in labels:
                actions.append(("seleccionar", "seleccionar", ""))
            for label in ("agregar", "crear", "ingresar"):
                cmd = _opt_cmd({label})
                if cmd:
                    actions.append((label, cmd, ""))
                    break
            for label in ("editar", "eliminar"):
                if label in labels:
                    name = label.capitalize() if title == "/session" else label
                    actions.append((name, label, ""))
            return actions + [("volver", "volver", "")]
        if items:
            if title == "/session":
                return [("Nueva", "__new__", ""), ("volver", "volver", "")]
            for candidate in ("agregar", "crear", "ingresar"):
                cmd = _opt_cmd({candidate})
                if cmd:
                    return [(cmd, cmd, ""), ("volver", "volver", "")]
            if "seleccionar" in labels:
                return [("seleccionar", "seleccionar", ""), ("volver", "volver", "")]
            return [("volver", "volver", "")]
        if title in ENTITY_MENUS:
            # Sin filas que seleccionar: solo verbos que no requieren una entidad.
            for candidate in ("agregar", "crear", "ingresar"):
                cmd = _opt_cmd({candidate})
                if cmd:
                    return [(cmd, cmd, ""), ("volver", "volver", "")]
        return [("volver", "volver", "")]

    def _panel_rows(self, cols: int) -> tuple[list[tuple[str, str, bool]], list[tuple[str, str, str]]]:
        """Filas de Zona 2 sin números, con viñeta `-`, `▸` y `*` de estado."""
        width = max(1, cols - 4)
        ellipsis = "…" if self._unicode else ">"
        options = menu_options(self.panel)
        items = list_options(self.panel)
        title = panel_title(self.panel)
        actions = self._contextual_actions(title, options, items)
        focus_order = {
            raw_index: order for order, raw_index in enumerate(focusable_indices(self.panel))
        }
        show_options = show_option_rows(
            title, options, items, [line for line in self.panel if _RESULT_RE.match(line)]
        )
        rows: list[tuple[str, str, bool]] = []
        for raw_index, line in enumerate(self.panel):
            if _BACK_RE.match(line) or _TITLE_RE.match(line):
                continue
            if _OPTION_RE.match(line) and not show_options:
                continue  # las opciones con lista van en la barra, nunca dos veces
            option = _OPTION_RE.match(line)
            listed = _LIST_RE.match(line)
            provider = _PROVIDER_RE.match(line)
            listed_or_option = listed or option
            marker = listed_or_option.group(2) if listed_or_option else None
            raw_mark = listed_or_option.group(1) if listed_or_option else None
            if provider:
                marker = str(sum(1 for prev in self.panel[:raw_index] if _PROVIDER_RE.match(prev)) + 1)
                raw_mark = provider.group(1)
            if self._selected_marker is not None:
                marked = marker is not None and (
                    marker == self._selected_marker
                    or (self._selected_marker in line and not self._selected_marker.isdigit())
                )
            else:
                marked = raw_mark == "*"
            if listed_or_option or provider:
                body = (
                    listed_or_option.group(3)
                    if listed_or_option
                    else " ".join(line[5:].split())
                )
                gap = "  " if marked else " "
                text = f"  {'*' if marked else ' '}{gap}- {body}"
            else:
                text = line
            style = "section" if _SECTION_RE.match(line) else ""
            if line.lstrip().startswith("* [OK]"):
                style = "ok"
            order = focus_order.get(raw_index)
            focused = not self._in_bar and order is not None and order == self._list_cursor
            if len(text) > width:
                text = text[: width - 1] + ellipsis
            if focused and text:
                text = self._cursor() + text[1:]
            rows.append((text, style, focused))
        return rows, actions

    def _max_zone2(self, lines: int) -> int:
        """Alto máximo de Zona 2: reserva estado, separadores y ≥1 fila de Zona 1."""
        return max(1, lines - 8)

    def _follow_cursor(self, rows: list[tuple[str, str, bool]], capacity: int) -> None:
        """Ajusta `_panel_scroll` (fila superior) para que `▸` quede a la vista."""
        if capacity <= 0:
            return
        selected = next((index for index, (_, _, flag) in enumerate(rows) if flag), None)
        hidden = max(0, len(rows) - capacity)
        if selected is None:
            self._panel_scroll = hidden  # sin fila activa, mostrar el final del panel
            return
        start = max(0, min(self._panel_scroll, hidden))
        if selected < start:
            self._panel_scroll = selected
        elif selected >= start + capacity:
            self._panel_scroll = max(0, selected - capacity + 1)

    def _action_line(self, actions: list[tuple[str, str, str]]) -> str:
        """Barra única de acciones, sin números, con `▸` sobre el botón activo."""
        active = self._bar_cursor if self._in_bar else None
        parts: list[str] = []
        for index, (label, _command, hint) in enumerate(actions):
            mark = self._cursor() if index == active else ""
            separator = "  " if (index and label == "volver") else (" " if index else "")
            if label in ("volver", "Nueva"):
                parts.append(f"{separator}[{mark} {label} ]")
            else:
                parts.append(f"{separator}[{mark}{label}]" + (f" {hint}" if hint else ""))
        return "  " + "".join(parts)

    def _zone2_plan(
        self, cols: int, edit: _LineEdit | None, matches: list[str]
    ) -> tuple[int, str, object]:
        """Contenido dinámico de Zona 2: `(alto, tipo, payload)`.

        El alto lo decide el contenido (nunca un valor fijo); Zona 1 recibe el
        espacio restante y Zona 3 permanece anclada al pie.
        """
        max_h = self._max_zone2(self._stdscr.getmaxyx()[0])
        if self._help_open:
            capacity = max(1, max_h - 3)
            start = max(0, min(self._help_scroll, max(0, len(SHORTCUTS) - capacity)))
            rows = [(" atajos · ↑↓ desplazar · otra tecla cierra", "muted")]
            rows.extend((f" {name:<14} {description}", "") for name, description in SHORTCUTS[start : start + capacity])
            return min(len(rows) + 2, max_h), "box", (rows, min(cols - 6, 96))
        if self._delete_cartel is not None:
            title, label, _ = self._delete_cartel
            width = min(cols - 6, 68)
            rows = [
                (" [!] eliminar", "cancel"),
                (f" {title}: {label}"[: width - 4], ""),
                (" Enter confirma · cualquier otra tecla cancela", "muted"),
            ]
            return min(len(rows) + 2, max_h), "box", (rows, width)
        if self._overlay is not None:
            return min(7, max_h), "overlay", self._overlay[1]
        if matches and edit and edit.buffer.startswith("/"):
            capacity = max(1, max_h - 3)
            size = min(MAX_SUGGESTIONS, capacity)
            start, end = suggestion_page(matches, self._suggest_cursor, size)
            visible = matches[start:end]
            rows = [
                (self._hint(f" comandos {start + 1}-{end}/{len(matches)} · ↑↓ elegir · Enter enviar"), "muted")
            ]
            for offset, name in enumerate(visible):
                mark = self._cursor() if start + offset == self._suggest_cursor else " "
                rows.append((f" {mark} {name}", "ok" if start + offset == self._suggest_cursor else ""))
            return min(len(rows) + 2, max_h), "box", (rows, min(cols - 4, 62))
        if self.panel and not self._panel_hidden:
            rows, actions = self._panel_rows(cols)
            buttons = self._action_line(actions) if actions else ""
            panel_capacity = min(len(rows), max(1, max_h - (1 if buttons else 0)))
            if self._should_follow:
                self._follow_cursor(rows, panel_capacity)
                self._should_follow = False
            hidden = max(0, len(rows) - panel_capacity)
            start = max(0, min(self._panel_scroll, hidden))
            visible_rows = rows[start : start + panel_capacity]
            height = panel_capacity + (1 if buttons else 0)
            return height, "panel", (visible_rows, buttons, hidden)
        return 0, "none", None

    def _layout(
        self, edit: _LineEdit | None = None, matches: list[str] | None = None
    ) -> tuple[int, int, int, int, int, str, object]:
        """`(z1_top, z1_height, z2_top, z2_height, z3_top, kind, payload)`."""
        lines, cols = self._stdscr.getmaxyx()
        if lines < 12 or cols < 60:
            raise TooSmall
        z3_top = lines - 3
        z2_height, kind, payload = self._zone2_plan(cols, edit, matches or [])
        z2_top = z3_top - z2_height
        # Separador Z1/Z2 en z2_top - 1; Zona 1 ocupa 3..z2_top - 2.
        return 3, max(1, z2_top - 4), z2_top, z2_height, z3_top, kind, payload

    def _draw_status(self, cols: int) -> None:
        status = self.status
        self._put(
            0,
            0,
            (
                f"Yoke {__version__} | sesión: {status.get('session', '?')} | "
                f"modo: {status.get('mode', '?')} | "
                f"provider: {status.get('provider', '?')} | "
                f"modelo: {status.get('model', '?')}"
            ),
            self._attr("muted", bold=True),
        )
        self._put(
            1,
            0,
            (
                f"cwd: {status.get('cwd', '?')} | "
                f"turnos: {status.get('turnos', '0')} | "
                f"herramientas: {status.get('herramientas', '0')}"
            ),
            self._attr("muted"),
        )
        self._hline(2)

    def _draw_transcript(self, top: int, height: int, cols: int) -> None:
        rows = self._transcript_rows(cols)
        max_scroll = max(0, len(rows) - height)
        offset = max(0, min(self._scroll, max_scroll))
        total = len(rows)
        if total <= height:
            start = 0
        else:
            start = total - height - offset
        for i in range(height):
            y = top + i
            row_idx = start + i
            self._put(y, 0, " " * (cols - 1))
            if 0 <= row_idx < total:
                text, style = rows[row_idx]
                self._put(y, 1, text, self._attr(style))
        # Indicador de posición de scroll (solo cuando hay contenido arriba).
        if offset > 0 and height > 0:
            indicator = f" ↑ {offset} línea{'s' if offset != 1 else ''} arriba · RePg/ReAv o Ctrl+B/F "
            indicator = indicator[: max(0, cols - 2)]
            x = max(1, cols - len(indicator) - 1)
            self._put(top, x, indicator, self._attr("muted"))

    def _draw_prompt(
        self, z3_top: int, lines: int, cols: int, edit: _LineEdit | None,
        matches: list[str], in_menu: bool, hidden: int = 0,
    ) -> None:
        """Zona 3: siempre prompt rotulado + ayuda, en las últimas dos filas."""
        role = "menu" if in_menu else self._role
        prompt_text = getattr(self, "_current_prompt", "")
        label = prompt_label(role, self._unicode, prompt_text)
        self._put(lines - 2, 0, " " * (cols - 1))
        self._put(lines - 2, 0, label + (edit.buffer if edit else ""), self._attr(""))
        if matches and edit and edit.buffer.startswith("/"):
            hint = "↑↓/RePg elegir · Enter enviar · Tab completar · Esc cerrar"
        else:
            hint = self._context_hint or prompt_hint(role, self._unicode)
            if role == "menu" and hidden:
                hint += f" · RePg/ReAv panel ({hidden} filas)"
            elif role != "menu":
                hint += " · RePg/ReAv/Ctrl+B/F historial"
        self._put(lines - 1, 0, " " * (cols - 1))
        self._put(lines - 1, 0, self._hint(hint), self._attr("muted"))

    def _contextual_hint(self, prompt: str, menu: bool, title: str) -> str:
        """Ayuda de la última línea de Z3: acción/modo + texto real del prompt.

        En campos y picks muestra qué pide `menus.py` en vez de un `texto:`
        genérico; en menús agrega el título del submenú activo. El prompt
        principal conserva su ayuda fija.
        """
        role = "menu" if menu else self._role
        if role == "prompt":
            return prompt_hint("prompt", self._unicode)
        mode = " · ".join(part for part in (title, self._subaction) if part)
        desc = " ".join(prompt.strip().split())
        if role == "menu":
            base = prompt_hint("menu", self._unicode)
            return f"{mode} · {base}" if mode else base
        arrows = "↑↓ fila" if self._unicode else "arriba/abajo fila"
        if role == "pick":
            return (
                f"{mode} · {desc} · {arrows} · Enter confirma · Esc cancela"
                if mode
                else f"{desc} · {arrows} · Enter confirma · Esc cancela"
            )
        if "texto a buscar" in prompt:
            enter = "Enter envía"
        elif "effort" in prompt:
            enter = "Enter mantiene"
        else:
            enter = "Enter confirma"
        head = f"{mode} · {desc}" if mode else desc
        return f"{head} · {enter} · Esc cancela · Ctrl+U limpia"

    def _draw_zone2(
        self, z2_top: int, cols: int, kind: str, payload: object, hidden: int = 0
    ) -> None:
        if kind == "box":
            rows, width = payload  # type: ignore[misc]
            left = max(1, (cols - width) // 2)
            self._draw_box(z2_top, left, width, rows)
        elif kind == "overlay":
            self._draw_overlay(z2_top, cols, payload)  # type: ignore[arg-type]
        elif kind == "panel":
            visible_rows, buttons, hidden = payload  # type: ignore[misc]
            for index, (text, style, selected) in enumerate(visible_rows):
                attr = self._attr("muted" if selected else style, bold=selected or style == "section")
                if style == "section" and curses is not None:
                    attr |= curses.A_UNDERLINE
                if selected and curses is not None:
                    attr |= curses.A_REVERSE
                self._put(z2_top + index, 0, " " * (cols - 1))
                self._put(z2_top + index, 1, text, attr)
            if buttons:
                self._put(z2_top + len(visible_rows), 0, " " * (cols - 1))
                self._put(z2_top + len(visible_rows), 1, buttons, self._attr("muted", bold=True))

    def _draw_box(self, top: int, left: int, width: int, rows: list[tuple[str, str]]) -> None:
        if curses is None:
            return
        h = "─" if self._unicode else "-"
        v = "│" if self._unicode else "|"
        tl, tr = ("┌", "┐") if self._unicode else ("+", "+")
        bl, br = ("└", "┘") if self._unicode else ("+", "+")
        inner = max(1, width - 2)
        self._put(top, left, tl + h * (width - 2) + tr, self._attr("muted"))
        for index, (text, style) in enumerate(rows):
            self._put(
                top + 1 + index,
                left,
                v + text[:inner].ljust(inner) + v,
                self._attr(style, bold=style == "cancel"),
            )
        self._put(top + len(rows) + 1, left, bl + h * (width - 2) + br, self._attr("muted"))

    def render(self, edit: _LineEdit | None = None, matches: list[str] | None = None,
               in_menu: bool = False) -> None:
        lines, cols = self._stdscr.getmaxyx()
        z1_top, z1_height, z2_top, z2_height, z3_top, kind, payload = self._layout(edit, matches)
        hidden = payload[2] if kind == "panel" else 0  # type: ignore[index]
        self._stdscr.erase()
        self._draw_status(cols)
        self._draw_transcript(z1_top, z1_height, cols)
        self._put(z2_top - 1, 0, " " * (cols - 1))
        if z2_height:
            self._hline(z2_top - 1)
            self._draw_zone2(z2_top, cols, kind, payload, hidden)
        self._hline(z3_top)
        self._draw_prompt(z3_top, lines, cols, edit, matches or [], in_menu, hidden)
        self._stdscr.refresh()

    def _draw_overlay(self, top: int, cols: int, index: int) -> None:
        proposal = self._overlay[0] if self._overlay else None
        if proposal is None or curses is None:
            return
        from .loop import format_action

        box_w = min(cols - 6, 76)
        left = max(1, (cols - box_w) // 2)
        labels = ("once", "always", "cancel")
        highlighted = "  ".join(
            (self._cursor() if pos == index else " ") + f"[ {label[0]} ] {label}"
            for pos, label in enumerate(labels)
        )
        self._draw_box(
            top,
            left,
            box_w,
            [
                (f"[RUN] {format_action(proposal.tool, proposal.arguments)}", ""),
                (f"risk: {proposal.risk.value.upper()} | cwd: {proposal.cwd}", "cancel"),
                ("", ""),
                (highlighted, ""),
                ("o/a/c o ←→ + enter | esc = cancel", "muted"),
            ],
        )

    def _read_key(self) -> object:
        try:
            key = self._stdscr.get_wch()
        except curses.error:
            return curses.KEY_RESIZE if curses is not None else None
        if key == "\x1b" and curses is not None:
            # Algunos terminales envían CSI (\x1b[B) aunque smkx pida \x1bOB.
            self._stdscr.timeout(30)
            seq = ""
            try:
                first = self._stdscr.get_wch()
                if first in ("[", "O"):
                    seq = str(first)
                    while len(seq) < 4:
                        ch = self._stdscr.get_wch()
                        if not isinstance(ch, str):
                            break
                        seq += ch
                        if ch.isalpha() or ch == "~":
                            break
            except curses.error:
                seq = ""
            finally:
                self._stdscr.timeout(-1)
            table = {
                "[A": curses.KEY_UP, "OA": curses.KEY_UP,
                "[B": curses.KEY_DOWN, "OB": curses.KEY_DOWN,
                "[C": curses.KEY_RIGHT, "OC": curses.KEY_RIGHT,
                "[D": curses.KEY_LEFT, "OD": curses.KEY_LEFT,
                "[H": curses.KEY_HOME, "OH": curses.KEY_HOME,
                "[F": curses.KEY_END, "OF": curses.KEY_END,
                "[3~": curses.KEY_DC, "[5~": curses.KEY_PPAGE, "[6~": curses.KEY_NPAGE,
            }
            if seq in table:
                return table[seq]
        return key

    def _add_history(self, history: list[str], text: str) -> None:
        value = text.strip()
        if not value:
            return
        if history and history[-1] == value:
            return
        history.append(value)

    def _arm_close_after(self, title: str | None = None) -> None:
        """Cierra el submenú al completar la acción, sin tocar `menus.py`."""
        name = (self._prev_title if title is None else title).split(" · ")[0]
        if name:
            self._close_after = name

    def _nav_keys(self) -> tuple[object, ...]:
        if curses is None:
            return ()
        return (curses.KEY_UP, curses.KEY_DOWN, curses.KEY_PPAGE, curses.KEY_NPAGE)

    def _start_delete(self, marker: str, label: str) -> None:
        """Abre el cartel único de eliminación sobre la fila bajo cursor."""
        self._delete_cartel = (panel_title(self.panel), label, marker)

    def _exec_action(self, action: tuple[str, str, str], history: list[str]) -> str | None:
        """Ejecuta un botón de la barra; `None` significa que sigue el bucle."""
        _label, command, _hint = action
        if command == "volver":
            return "volver"
        if command == "__new__":
            self._pending_command = "/new"
            return self._submit("volver", history)
        if command == "__detail__":
            detail = self._detail_marker or next(
                (line for line in self.panel if _RESULT_RE.match(line)), None
            )
            if detail:
                name = detail.lstrip("- ").split(":")[0].strip()
                if name:
                    self._panel_marker = name
                    self._pending_command = "/tools"
            return self._submit("volver", history)
        if command == "eliminar":
            marker = self._selected_marker or ""
            self._start_delete(marker, marker)
            return None
        if command in ("seleccionar", "editar", "abrir"):
            self._preselect = self._selected_marker
        self._subaction = _label.lower()
        return self._submit(command, history)

    def _prompt_loop(self, prompt: str, menu: bool, history: list[str]) -> str:
        edit = _LineEdit()
        self._current_prompt = prompt
        options = menu_options(self.panel) if menu else []
        pick = is_pick_prompt(prompt)
        items = list_options(self.panel) if (menu and options) or pick else []
        title = panel_title(self.panel)
        labels = [label.lower() for _, label, _ in options]
        focus_indices = focusable_indices(self.panel) if menu else []
        show_options = show_option_rows(
            title, options, items, [line for line in self.panel if _RESULT_RE.match(line)]
        )
        nav_keys = self._nav_keys()
        marked = next(
            (
                index for index, raw in enumerate(focus_indices)
                if re.match(r"^\s*\*", self.panel[raw])
            ),
            0,
        )
        self._list_cursor = marked
        actions = self._contextual_actions(title, options, items) if menu else []
        self._in_bar = menu and (title == "/discover" or not focus_indices)
        self._bar_cursor = len(actions) - 1 if title == "/discover" else 0
        self._role = prompt_role(prompt, menu)
        self._panel_hidden = self._role == "field"  # carga de texto: Z2 se achica
        while True:
            matches = (
                completions(edit.buffer)
                if not menu and not self._suggest_dismissed and edit.buffer.startswith("/")
                else []
            )
            if matches:
                self._suggest_cursor = max(0, min(self._suggest_cursor, len(matches) - 1))
            actions = self._contextual_actions(title, options, items) if menu else []
            self._context_hint = self._contextual_hint(
                prompt, menu, title or self._prev_title or self._command
            )
            self.render(edit, matches, in_menu=menu)
            key = self._read_key()
            if curses is not None and key == curses.KEY_RESIZE:
                self._scroll = 0
                self._suggest_cursor = 0
                continue
            if self._help_open:
                if key in nav_keys:
                    delta = -1 if key in (curses.KEY_UP, curses.KEY_PPAGE) else 1
                    self._help_scroll = max(0, self._help_scroll + delta)
                else:
                    self._help_open = False  # la tecla solo cierra, no escribe
                continue
            if self._delete_cartel is not None:
                decision = cartel_decision(key)
                if decision is None:
                    continue
                target = self._delete_cartel
                self._delete_cartel = None
                if decision == "confirm":
                    self._auto_confirm_delete = True
                    self._preselect = target[2]
                    return self._submit("eliminar", history)
                continue

            if matches:
                # Mientras navegás historial, ↑/↓ siguen siendo historial (no sugerencias).
                if key in nav_keys and not (edit.history is not None and key in (getattr(curses, 'KEY_UP', None), getattr(curses, 'KEY_DOWN', None))):
                    delta = -1 if key in (curses.KEY_UP, curses.KEY_PPAGE) else 1
                    page = MAX_SUGGESTIONS if key in (curses.KEY_PPAGE, curses.KEY_NPAGE) else 1
                    self._suggest_cursor = (self._suggest_cursor + delta * page) % len(matches)
                    continue
                if key == "\x1b":
                    self._suggest_dismissed = True
                    continue
                if key == "\t" or (curses is not None and key == curses.KEY_BTAB):
                    if not edit.completion_base:
                        edit.completion_base = edit.buffer
                    base = completions(edit.completion_base) or matches
                    self._completion_step = max(
                        0, self._completion_step + (-1 if key == curses.KEY_BTAB else 1)
                    )
                    index = (self._completion_step - 1) % len(base)
                    edit.buffer = base[index]
                    edit.cursor = len(edit.buffer)
                    edit.history = None
                    self._suggest_cursor = index % len(matches)
                    continue
                if key in ("\n", "\r") or (curses is not None and key == curses.KEY_ENTER):
                    return self._submit(matches[self._suggest_cursor], history, prompt_label(self._role, self._unicode, prompt))
            elif menu and not edit.buffer:
                if key == "?":
                    self._help_open = True
                    self._help_scroll = 0
                    continue
                if key in nav_keys:
                    delta = -1 if key in (curses.KEY_UP, curses.KEY_PPAGE) else 1
                    page = 5 if key in (curses.KEY_PPAGE, curses.KEY_NPAGE) else 1
                    paging = key in (curses.KEY_PPAGE, curses.KEY_NPAGE)
                    _, _, _, _, _, kind, payload = self._layout(edit, matches)
                    hidden = payload[2] if kind == "panel" else 0  # type: ignore[index]
                    if paging and hidden:
                        # Panel más largo que Zona 2: RePg/ReAv desplazan sin volver a ▸.
                        self._panel_scroll = max(0, min(hidden, self._panel_scroll + delta * page))
                        self._should_follow = False
                    elif self._in_bar:
                        if key == curses.KEY_UP:
                            self._in_bar = False
                            self._list_cursor = max(0, len(focus_indices) - 1)
                        else:
                            self._bar_cursor = (self._bar_cursor + delta) % max(1, len(actions))
                        self._should_follow = True
                    elif focus_indices:
                        if key == curses.KEY_DOWN and self._list_cursor >= len(focus_indices) - 1:
                            self._in_bar = True
                            self._bar_cursor = 0
                        elif key == curses.KEY_UP and self._list_cursor == 0:
                            self._list_cursor = len(focus_indices) - 1
                        else:
                            self._list_cursor = max(
                                0, min(len(focus_indices) - 1, self._list_cursor + delta)
                            )
                        self._should_follow = True
                    continue
                if curses is not None and key in (curses.KEY_LEFT, curses.KEY_RIGHT) and actions:
                    if self._in_bar:
                        self._bar_cursor = (
                            self._bar_cursor + (-1 if key == curses.KEY_LEFT else 1)
                        ) % len(actions)
                    else:
                        self._bar_cursor = 0 if key == curses.KEY_RIGHT else len(actions) - 1
                    self._in_bar = True
                    self._should_follow = True
                    continue
                current_raw = (
                    focus_indices[self._list_cursor]
                    if self._list_cursor < len(focus_indices)
                    else None
                )
                current_marker = row_marker(self.panel, current_raw) if current_raw is not None else None
                current_item = next((it for it in items if it[0] == current_marker), None)
                if key == "D" and not self._in_bar and current_item and "eliminar" in labels:
                    self._start_delete(current_item[0], current_item[1])
                    continue
                if not self._in_bar:
                    shortcut = shortcut_answer(key, labels, current_marker)
                    if shortcut is not None:
                        answer, marker = shortcut
                        self._preselect = marker
                        self._subaction = answer
                        return self._submit(answer, history)
                if key in ("\n", "\r") or (curses is not None and key == curses.KEY_ENTER):
                    if self._in_bar:
                        answer = self._exec_action(actions[self._bar_cursor], history)
                        if answer is None:
                            continue
                        return answer
                    if self._list_cursor < len(focus_indices):
                        line = self.panel[focus_indices[self._list_cursor]]
                        if show_options and _OPTION_RE.match(line):
                            answer = options[self._list_cursor][1].lower()
                            self._subaction = answer
                            return self._submit(answer, history)
                        if current_item:
                            self._selected_marker = current_item[0]
                            # v0.20: mover foco a la barra de acciones (primer botón).
                            # En elecciones de valor (/effort,/mode) no hay filas de lista
                            # navegables con este flujo; /discover salta a ver detalle.
                            if actions:
                                self._in_bar = True
                                self._bar_cursor = 0
                            # Para /model, seleccionar aplica directo (evita pasos extra).
                            if title == "/model" and actions and actions[0][1] == "seleccionar":
                                answer = self._exec_action(actions[0], history)
                                if answer is None:
                                    continue
                                return answer
                            continue  # Enter sobre una fila: selecciona y cambia la barra
                        if title == "/discover" and _RESULT_RE.match(line):
                            self._detail_marker = line
                            self._in_bar = True
                            self._bar_cursor = 0  # [ver detalle]
                            continue
                    return ""
                if key == "\x1b":
                    return "volver"
            elif pick and not edit.buffer and items and key in nav_keys:
                delta = -1 if key in (curses.KEY_UP, curses.KEY_PPAGE) else 1
                page = 5 if key in (curses.KEY_PPAGE, curses.KEY_NPAGE) else 1
                self._list_cursor = (self._list_cursor + delta * page) % len(items)
                self._should_follow = True
                continue
            elif (
                pick and not edit.buffer and items
                and key in ("\n", "\r", curses.KEY_ENTER)
            ):
                self._arm_close_after()
                return self._submit(items[self._list_cursor][0], history)
            if pick and isinstance(key, str) and key.isdigit():
                continue  # sin números visibles, los dígitos no accionan nada

            if self._role == "prompt" and not edit.buffer and key == "?":
                self._help_open = True
                self._help_scroll = 0
                continue
            # Scroll Z1 (transcripción): RePg/ReAv y Ctrl+B/Ctrl+F.
            # ↑/↓ quedan reservados para historial del prompt.
            scroll_keys = {getattr(curses, 'KEY_PPAGE', None), getattr(curses, 'KEY_NPAGE', None), '\x02', '\x06'}
            is_scroll = key in scroll_keys
            # hidden solo existe en el flujo de menú; calcularlo seguro acá.
            _hidden = 0
            if menu:
                try:
                    _, _, _, _, _, _kind, _payload = self._layout(edit, matches)
                    _hidden = _payload[2] if _kind == "panel" else 0  # type: ignore[index]
                except Exception:
                    _hidden = 0
            panel_owns_page = menu and _hidden and key in (getattr(curses, 'KEY_PPAGE', None), getattr(curses, 'KEY_NPAGE', None))
            pick_owns_page = pick and not edit.buffer and items and key in (getattr(curses, 'KEY_PPAGE', None), getattr(curses, 'KEY_NPAGE', None))
            if is_scroll and not matches and not panel_owns_page and not pick_owns_page:
                lines, cols = self._stdscr.getmaxyx()
                _, _, _, z2_height, _, _, _ = self._layout(edit, matches)
                z1_height = max(1, (lines - 3 - z2_height) - 4)
                max_scroll = max(0, len(self._transcript_rows(cols)) - z1_height)
                page = max(1, z1_height - 1)
                going_up = key in (getattr(curses, 'KEY_PPAGE', None), '\x02')
                delta = page if going_up else -page
                self._scroll = max(0, min(max_scroll, self._scroll + delta))
                continue
            if key in ("\n", "\r") or (curses is not None and key == curses.KEY_ENTER):
                if edit.buffer.strip():
                    label = None if menu else prompt_label(self._role, self._unicode, prompt)
                    return self._submit(edit.buffer, history, label)
                return "" if not menu else "volver"
            if key == "\x1b":
                return "volver" if menu else ""
            if key == "\x03":
                edit.buffer = ""
                edit.cursor = 0
                edit.history = None
                edit.completion_base = ""
                self._completion_step = 0
                self._suggest_cursor = 0
                self._suggest_dismissed = False
                continue
            if key == "\x04" and not edit.buffer:
                raise EOFError
            # En menú/pick no se permite escribir: se fuerza usar la lista.
            if self._role in ("menu", "pick"):
                continue
            if edit_key(key, edit, history):
                edit.completion_base = ""
                self._completion_step = 0
                self._suggest_cursor = 0
                self._suggest_dismissed = False
                continue

    def _submit(self, line: str, history: list[str], echo_label: str | None = None) -> str:
        if line.strip():
            self._add_history(history, line)
            # Persistir solo historial del prompt principal (no campos sensibles).
            if history is self.history and self._persist_prompt_history is not None:
                try:
                    self._persist_prompt_history(line)
                except (OSError, sqlite3.Error) as exc:
                    if not self._history_warned:
                        self._history_warned = True
                        self.live(f"[WARN] No se pudo guardar historial: {exc}", "degraded")
        if echo_label is not None:
            self.live(echo_label + line, "")
        return line

    def out(self, text: str = "") -> None:
        self._panel_hidden = False
        # `menus.py` emite bloques multilínea (p.ej. HELP): cada línea es una fila.
        parts = text.split("\n") if "\n" in text else [text]
        title = panel_title(parts)
        if title:
            # Solo se conservan resultados de /discover entre búsquedas.
            # Los demás submenús se reimprimen completos en cada vuelta.
            carried: list[str] = []
            if title == "/discover":
                seen: set[str] = set()
                for line in self.panel:
                    if _TITLE_RE.match(line):
                        continue
                    if _LIST_RE.match(line) or _PROVIDER_RE.match(line) or _RESULT_RE.match(line):
                        key = _line_key(line)
                        if key not in seen:
                            seen.add(key)
                            carried.append(line)
            self.panel = parts + carried
            self._prev_title = title
            self._subaction = None
            marked = None
            for raw_index, line in enumerate(self.panel):
                if re.match(r"^\s*\*\s*\[", line):
                    m = _LIST_RE.match(line)
                    if m:
                        marked = m.group(2)
                        break
            self._selected_marker = (
                self._panel_marker if title == "/tools" and self._panel_marker else marked
            )
            self._panel_marker = None
            self._detail_marker = None
            focus = focusable_indices(self.panel)
            if self._selected_marker is not None:
                for i, raw in enumerate(focus):
                    if row_marker(self.panel, raw) == self._selected_marker:
                        self._list_cursor = i
                        break
                else:
                    self._list_cursor = 0
            else:
                self._list_cursor = 0
            self._bar_cursor = 0
            self._in_bar = title == "/discover"
            self._bar_cursor = 2 if title == "/discover" else 0  # [ volver ] por defecto
            self._suggest_cursor = 0
            self._should_follow = True
        else:
            for part in parts:
                if part and (_LIST_RE.match(part) or _PROVIDER_RE.match(part) or _RESULT_RE.match(part)):
                    key = _line_key(part)
                    for index, old in enumerate(self.panel):
                        if not _TITLE_RE.match(old) and _line_key(old) == key:
                            self.panel.pop(index)
                            break
                self.panel.append(part)
            if "[OK]" in text:
                self._last_ok = text.strip()
                self._arm_close_after()  # acción completada: cerrar al volver al menú

    def ask(self, prompt: str = "  > ") -> str:
        if self._close_after and is_menu_prompt(prompt) and panel_title(self.panel) == self._close_after:
            # `menus.py` reabrió el mismo submenú tras aplicar la opción.
            if self._last_ok:
                self.live(self._last_ok, "ok")
                self._last_ok = None
            self._close_after = None
            self.panel = []
            self._prev_title = ""
            self._selected_marker = None
            self._detail_marker = None
            return "volver"
        if self._preselect is not None and is_pick_prompt(prompt):
            answer = self._preselect
            self._preselect = None
            # No cerrar submenú aquí: seleccionar/editar/abrir pueden necesitar
            # seguir en el mismo menú (ej. /tools marca selección y vuelve al loop).
            # El cierre lo decide out() ante [OK] o el handler del menú.
            return self._submit(answer, self._ask_history)
        if self._auto_confirm_delete:
            if panel_title(self.panel).endswith("· eliminar"):
                self._auto_confirm_delete = False
                self._preselect = None
                return "confirmar"
            self._auto_confirm_delete = False
        self._preselect = None
        if "texto a buscar" in prompt:
            # `/discover` pide una consulta nueva: Zona 2 se achica a 0 filas.
            self.panel = []
            self._panel_scroll = 0
        menu = is_menu_prompt(prompt)
        return self._prompt_loop(prompt, menu, self._ask_history)

    def read_line(self, prompt: str = "> ") -> str:
        self._command = None
        if self._pending_command is not None:
            command = self._pending_command
            self._pending_command = None
            self._command = command.split()[0] if command.startswith("/") else None
            return self._submit(command, self.history, prompt_label("prompt", self._unicode))
        self.panel = []
        self._prev_title = ""
        self._subaction = None
        self._context_hint = None
        self._close_after = None
        self._last_ok = None
        self._panel_scroll = 0
        self._completion_step = 0
        self._suggest_cursor = 0
        self._suggest_dismissed = False
        self._role = "prompt"
        line = self._prompt_loop(prompt, False, self.history)
        self._command = line.split()[0] if line.startswith("/") else None
        return line

    def live(self, text: str = "", style: str = "") -> None:
        if not style:
            style = status_style(text)
        self.transcript.append((text, style))
        self._scroll = 0
        if self._overlay is None:
            self.render()

    def banner(self, lines: list[str]) -> None:
        if lines:
            self.live(lines[-1], "muted")

    def confirm(self, proposal: Proposal) -> str:
        self._overlay = (proposal, 0)
        try:
            while self._overlay is not None:
                self.render()
                decision, index = overlay_decision(self._read_key(), self._overlay[1])
                if decision is not None:
                    return decision
                self._overlay = (proposal, index)
            return "cancel"
        finally:
            self._overlay = None

    def set_status(self, **kwargs) -> None:
        self.status.update({key: str(value) for key, value in kwargs.items()})

    def refresh(self) -> None:
        self.render()
