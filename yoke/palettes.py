"""Paletas semánticas de la TUI: 4 paletas, símbolos fijos y atributos.

Los símbolos `[RUN]`/`[OK]`/`[ERROR]`/`[CANCEL]`/`[DEGRADADO]`/`[WARN]`/`[INFO]`
son codificación redundante y nunca cambian. Solo cambian color y atributo.
Anclas fijas: ok=verde, error=rojo, alerta=amarillo, info=azul.
"""
from __future__ import annotations

_TOKEN_ALIASES = {
    "muted": "info",
    "section": "info",
    "alerta": "warn",
    "": "text",
}


def canonical_token(style: str) -> str:
    """Normaliza alias históricos de la UI a tokens semánticos."""
    return _TOKEN_ALIASES.get(style, style)


# Cada token: (hex o None = fg por defecto, atributos).
PALETTES: dict[str, dict[str, tuple[str | None, frozenset[str]]]] = {
    "classic": {
        "text": (None, frozenset()),
        "response": (None, frozenset({"dim"})),
        "info": ("#4da3ff", frozenset()),
        "ok": ("#3fcf5f", frozenset()),
        "error": ("#ff5c5c", frozenset({"bold"})),
        "warn": ("#e4d433", frozenset()),
        "cancel": ("#d94fd9", frozenset()),
        "degraded": ("#4da3ff", frozenset({"dim"})),
        "run": ("#4da3ff", frozenset({"bold"})),
    },
    "dusk": {
        "text": (None, frozenset()),
        "response": (None, frozenset({"dim"})),
        "info": ("#6f9bd1", frozenset({"dim"})),
        "ok": ("#5fb86b", frozenset()),
        "error": ("#e06a5f", frozenset({"bold"})),
        "warn": ("#e0b35f", frozenset()),
        "cancel": ("#e0b35f", frozenset({"dim"})),
        "degraded": ("#6f9bd1", frozenset({"dim"})),
        "run": ("#e08a4f", frozenset()),
    },
    "contrast": {
        "text": (None, frozenset()),
        "response": (None, frozenset({"dim"})),
        "info": ("#ffffff", frozenset({"bold"})),
        "ok": ("#39ff6a", frozenset({"bold"})),
        "error": ("#ff2b2b", frozenset({"bold", "underline"})),
        "warn": ("#ffe400", frozenset({"bold"})),
        "cancel": ("#ff2bdc", frozenset({"bold"})),
        "degraded": ("#4da3ff", frozenset({"bold", "underline"})),
        "run": ("#4da3ff", frozenset({"bold", "underline"})),
    },
    "mono": {
        "text": (None, frozenset()),
        "response": (None, frozenset({"dim"})),
        "info": (None, frozenset({"underline"})),
        "ok": (None, frozenset()),
        "error": (None, frozenset({"bold"})),
        "warn": (None, frozenset()),
        "cancel": (None, frozenset({"underline"})),
        "degraded": (None, frozenset({"dim"})),
        "run": (None, frozenset()),
    },
}
PALETTE_NAMES = tuple(PALETTES)

# Con COLORS <= 16 se fuerza Clásico en 8 ANSI de la tabla acordada
# (peticion.md):info=azul, ok=verde, error=rojo+bold, warn=amarillo,
# cancel=magenta, degraded=azul+dim, run=azul+bold.
ANSI8_CLASSIC: dict[str, tuple[int | None, frozenset[str]]] = {
    "text": (None, frozenset()),
    "response": (None, frozenset({"dim"})),
    "info": (4, frozenset()),
    "ok": (2, frozenset()),
    "error": (1, frozenset({"bold"})),
    "warn": (3, frozenset()),
    "cancel": (5, frozenset()),
    "degraded": (4, frozenset({"dim"})),
    "run": (4, frozenset({"bold"})),
}

_CUBE = (0, 95, 135, 175, 215, 255)
def _rgb_256() -> list[tuple[int, int, int]]:
    # Solo el cubo 6x6x6 y la escala de grises (16..255): los índices 0..15
    # dependen del tema del terminal, no del color hex pedido.
    table: list[tuple[int, int, int]] = []
    for r in _CUBE:
        for g in _CUBE:
            for b in _CUBE:
                table.append((r, g, b))
    for step in range(24):
        gray = 8 + 10 * step
        table.append((gray, gray, gray))
    return table


_RGB_TABLE = _rgb_256()


def hex_to_256(color: str) -> int:
    """Aproxima un `#RRGGBB` al índice más cercano de la paleta xterm-256."""
    raw = color.lstrip("#")
    target = (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
    best_index = 16
    best_distance = float("inf")
    for offset, rgb in enumerate(_RGB_TABLE):
        distance = sum((a - b) ** 2 for a, b in zip(target, rgb))
        if distance < best_distance:
            best_distance = distance
            best_index = 16 + offset
    return best_index


def effective_palette(
    name: str, colors: int, *, no_color: bool = False
) -> tuple[str, dict[str, tuple[int | None, frozenset[str]]]]:
    """Resuelve `(nombre_efectivo, spec)` según la capacidad del terminal.

    Sin color se devuelve `mono` (solo atributos). Con <= 16 colores se
    fuerza `classic` ANSI de 8 colores. Con >= 256 se usan los hex de la
    paleta elegida.
    """
    if no_color or colors <= 0:
        spec = {
            token: (None, attrs)
            for token, (_hex, attrs) in PALETTES["mono"].items()
        }
        return "mono", spec
    if colors <= 16:
        return "classic", dict(ANSI8_CLASSIC)
    chosen = name if name in PALETTES else "classic"
    spec = {
        token: (None if hex_color is None else hex_to_256(hex_color), attrs)
        for token, (hex_color, attrs) in PALETTES[chosen].items()
    }
    return chosen, spec
