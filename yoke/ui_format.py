"""Helpers puros de formato y parseo para las vistas de Yoke.

Sin estado ni E/S: comparten constantes y regex entre ``ui.py`` y los tests.
"""
from __future__ import annotations

import os
import re

from . import menus

try:
    import curses
except ImportError:  # pragma: no cover - Windows sin curses
    curses = None  # type: ignore[assignment]


COMMANDS = tuple("/" + name for name in sorted((*menus.MENUS, "quit", "exit")))
_OPTION_RE = re.compile(r"^\s*(\*| ) \[\s+(\d+)\s+\] (.+)$")
_LIST_RE = re.compile(r"^\s*(\*| ) \[(\d+)\] (.+)$")
_FORM_ROW_RE = re.compile(r"^\s*\[(\d+)\]\s+([^\[\]:]{1,32}):\s*(.*)$")
_PROVIDER_RE = re.compile(r"^    (\*| ) (\S+)\s+(\S+)")
_TITLE_RE = re.compile(r"^\s*-- (.+) --\s*$")
_BACK_RE = re.compile(r"^\s*\[\s*volver\s*\]\s*$")
_RESULT_RE = re.compile(r"^\s*-\s+\S+")
_SECTION_RE = re.compile(r"^\s*[\wÁÉÍÓÚáéíóúñÑ ]{1,24}:\s*$")
_DEGRADADO_RE = re.compile(r"^\s*\[DEGRADADO\]")
_PICK_RE = re.compile(r"^\s*(nombre o número|número o id)")

MAX_SUGGESTIONS = 5
# Submenús cuyos verbos/acciones viven en la barra, no como filas `[ n ]`
# verticales (inclusive con lista vacía).
BAR_ACTIONS_MENUS = frozenset(
    {"/provider", "/model", "/session", "/tools", "/discover", "/history"}
)
SHORTCUTS = (
    ("Zonas", "Status · Z1 transcripción · Z2 dinámica (lista/formulario/barra/popup/modal) · Z3 prompt"),
    ("Global", "Esc cancela/vuelve · Enter confirma/envía · ↑↓ navega · sin números"),
    ("Z3 prompt", "> mensaje · nombre:/ruta:/valor: campo abierto · ↑↓ historial"),
    ("Z2 lista", "↑↓ filas y barra · Enter selecciona fila o ejecuta botón · ←→ botones"),
    ("Z2 formulario", "↑↓ fila · Enter/→ aplica gesto (elegir/rotar/escribir) · ← anterior · Esc volver"),
    ("Ventanita /", "↑↓/RePg eligen · Enter escribe y envía · Tab completa /comandos y rutas · Esc cierra"),
    ("Atajos", "c crear/agregar · e editar fila · D eliminar fila · ? atajos · Ctrl+D sale"),
    ("Confirmar", "D: Enter confirma, otra tecla cancela · Aprobación: o/a/c + Enter"),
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
        if "dirección" in p or "direccion" in p or "base_url" in p or "url" in p:
            return "dirección: " if unicode_ok else "direccion: "
        if "clave" in p or "api_key" in p or "key" in p:
            return "clave: "
        if "modelo" in p or "model" in p or "id" in p:
            return "modelo: "
        if "esfuerzo" in p or "effort" in p:
            return "esfuerzo: "
        if "riesgo" in p or "risk" in p:
            return "riesgo: "
        if "parámetros" in p or "parametros" in p:
            return "parámetros: " if unicode_ok else "parametros: "
        if "etiquetas" in p or "tags" in p:
            return "etiquetas: "
        if "directorio" in p or "path" in p or "ruta" in p:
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
        "prompt": "↑↓ historial · Tab completa /comandos y rutas · ? atajos · Ctrl+D sale",
        "menu": "↑↓ filas y barra · ←→ botones · Enter elige · c/e/D · ? atajos · Esc volver (sin escribir)",
        "pick": "↑↓ fila · Enter confirma · Esc cancela (sin escribir)",
        "field": "Enter confirma · Esc cancela · Ctrl+U limpia",
    }
    text = hints[role]
    return text if unicode_ok else text.replace("↑↓", "arriba/abajo").replace("←→", "izq/der").replace("·", "|")


def compact_hint(role: str, unicode_ok: bool = True) -> str:
    """Variante corta de la ayuda de Z3 cuando el ancho no alcanza."""
    hints = {
        "prompt": "↑↓ hist · Tab / y rutas · ? · Ctrl+D sale",
        "menu": "↑↓ · Enter · c/e/D · ? · Esc",
        "pick": "↑↓ · Enter · Esc",
        "field": "Enter · Esc · Ctrl+U",
    }
    text = hints[role]
    return text if unicode_ok else text.replace("↑↓", "arriba/abajo").replace("·", "|")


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
    return bool(options) and not items and not results and title not in BAR_ACTIONS_MENUS


def form_field_indices(panel: list[str]) -> list[tuple[int, int, str]]:
    """`(fila, número, etiqueta)` de cada campo `[n] etiqueta: valor` del formulario."""
    return [
        (index, int(match.group(1)), match.group(2).strip())
        for index, line in enumerate(panel)
        if (match := _FORM_ROW_RE.match(line))
    ]


def is_form_panel(panel: list[str]) -> bool:
    """True si Z2 muestra un formulario navegable en lugar de una lista de opciones."""
    return bool(form_field_indices(panel)) and not any(_OPTION_RE.match(line) for line in panel)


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


def is_ruta_prompt(prompt: str) -> bool:
    """True si el campo de Z3 pide una ruta (rotulación `ruta:`)."""
    return prompt_label("field", prompt=prompt) == "ruta: "


def is_cd_argument(buffer: str) -> bool:
    """True si el prompt principal está escribiendo el argumento de `/cd`."""
    return buffer.startswith("/cd ")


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


# Iconos opcionales de Z1 (glifos BMP de uso universal en terminales UTF-8).
# El `[TAG]` nunca cambia: el icono solo lo antecede cuando `show_icons` está on.
STATUS_ICONS: dict[str, str] = {
    "run": "▶",
    "ok": "●",
    "error": "■",
    "warn": "▲",
    "cancel": "⊘",
    "degraded": "◆",
    "info": "●",
}
ECHO_ICON = "❯"
RESPONSE_ICON = "↳"
DIVIDER_CHAR = "─"


def is_pedido_echo(text: str, style: str) -> bool:
    """True si una fila de Z1 es el eco de un pedido del usuario."""
    return style in ("", "text") and (
        text.startswith(f"{ECHO_ICON} ") or text.startswith("> ")
    )


def status_icon(token: str) -> str:
    """Icono que antecede al `[TAG]` de un evento, o `''` si no tiene."""
    return STATUS_ICONS.get(token, "")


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
    if stripped.startswith("[WARN]"):
        return "warn"
    if stripped.startswith("[INFO]"):
        return "info"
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
