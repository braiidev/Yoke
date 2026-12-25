"""Edición en el lugar (InlineEdit): patrón reutilizable para vistas Z2.

Un `InlineField` describe una fila con etiqueta legible, valores discretos o
pasos numéricos, formato de muestra y parseo. La vista solo decide qué gesto
corresponde: `→`/`Enter` avanza, `←` retrocede, y los campos abiertos piden un
valor acotado. Toda la semántica de valores vive acá para reutilizar el patrón
en otros menús sin duplicar lógica ni mostrar claves internas.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from pathlib import Path

from .paths import resolve_path

_BOOL_CHOICES: tuple[tuple[object, str], ...] = ((False, "No"), (True, "Sí"))


@dataclass(frozen=True)
class InlineField:
    clave: str
    etiqueta: str
    kind: str  # "choice" | "number" | "path"
    choices: tuple[tuple[object, str], ...] = ()
    step: int | float = 1
    minimum: int | float = 0
    maximum: int | float = 0
    default: object = None
    entero: bool = False
    unidad: str = ""
    cero: str = ""  # texto visible cuando el valor numérico es 0

    def display(self, value: object) -> str:
        if self.kind == "choice":
            for canonical, label in self.choices:
                if canonical == value:
                    return label
            return str(value)
        if self.kind == "path":
            return str(value) if value else "(path actual)"
        if self.cero and not value:
            return self.cero
        if self.unidad:
            return f"{_num(value, self.entero)} {self.unidad}"
        return _num(value, self.entero)

    def step_value(self, value: object, direction: int) -> tuple[object | None, bool]:
        """Devuelve `(nuevo valor, abrir campo)`; `direction` es +1 o -1."""
        if self.kind == "path":
            return None, True
        if self.kind == "choice":
            canonical = [c for c, _ in self.choices]
            try:
                index = canonical.index(value)
            except ValueError:
                index = 0
            return canonical[(index + direction) % len(canonical)], False
        current = float(value)
        candidate = current + direction * self.step
        candidate = max(float(self.minimum), min(float(self.maximum), candidate))
        return (int(candidate) if self.entero else round(candidate, 6)), False

    def parse(self, raw: str, base: str | None = None) -> tuple[object | None, str | None]:
        """Acepta la etiqueta visible, el valor canónico o un número en rango."""
        text = raw.strip()
        if not text:
            return None, "Valor vacío."
        if text == "-":
            return self.default, None
        if self.kind == "choice":
            needle = _norm(text)
            for canonical, label in self.choices:
                aliases = {_norm(str(canonical)), _norm(label)}
                if isinstance(canonical, bool):
                    aliases |= (
                        {"on", "si", "sí", "true", "yes", "1"}
                        if canonical
                        else {"off", "no", "false", "0"}
                    )
                if needle in aliases:
                    return canonical, None
            return None, f"Elegí uno de: {', '.join(label for _, label in self.choices)}."
        if self.kind == "path":
            if not text:
                return "", None
            path = resolve_path(text, base)
            if not path.is_dir():
                return None, "La ruta debe ser un directorio existente."
            return str(path), None
        kind = int if self.entero else float
        try:
            parsed = kind(text)
        except ValueError:
            return None, f"Se esperaba un número {'entero' if self.entero else 'decimal'}."
        if not self.minimum <= parsed <= self.maximum:
            return None, f"Fuera de rango: {self.minimum}–{self.maximum}."
        return parsed, None

    def field_prompt(self, value: object) -> str:
        """Texto del campo Z3 cuando el ajuste no se puede ciclar."""
        if self.kind == "path":
            return f"  {self.etiqueta} [{self.display(value)}] (vacío = path actual, '-' restaura): "
        if self.kind == "choice":
            options = ", ".join(label for _, label in self.choices)
            return f"  {self.etiqueta} [{self.display(value)}] ({options}, '-' restaura): "
        return (
            f"  {self.etiqueta} [{self.display(value)}] "
            f"({self.minimum}–{self.maximum}, '-' restaura): "
        )


def _num(value: object, entero: bool) -> str:
    if entero:
        return str(int(value))
    return f"{float(value):g}"


def _norm(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFD", text.lower())
        if unicodedata.category(ch) != "Mn"
    )


INLINE_CONFIG_FIELDS: tuple[InlineField, ...] = (
    InlineField(
        "theme", "Tema", "choice",
        choices=(("classic", "Clásico"), ("dusk", "Atardecer"),
                 ("contrast", "Alto contraste"), ("mono", "Monocromático")),
        default="classic",
    ),
    InlineField("show_commands_in_z1", "Comandos en Z1", "choice", choices=_BOOL_CHOICES, default=False),
    InlineField("prompt_history_limit", "Historial del prompt", "number",
                step=100, minimum=0, maximum=5000, default=500, entero=True, cero="Sin límite"),
    InlineField("restore_last_session", "Restaurar última sesión", "choice", choices=_BOOL_CHOICES, default=True),
    InlineField("default_cwd", "Directorio inicial", "path", default=""),
    InlineField("default_mode", "Modo inicial", "choice",
                choices=(("manual", "Manual"), ("automatic", "Automático")),
                default="manual"),
    InlineField("always_scope", "Alcance de aprobaciones", "choice",
                choices=(("session", "Sesión"), ("persistent", "Persistente")),
                default="session"),
    InlineField("history_filter_secrets", "Filtrar secretos", "choice", choices=_BOOL_CHOICES, default=True),
    InlineField("request_timeout", "Tiempo de espera", "number",
                step=15, minimum=1, maximum=600, default=60.0, unidad="s"),
    InlineField("models_cache_ttl", "Caché de modelos", "number",
                step=60, minimum=0, maximum=3600, default=0, entero=True, unidad="s", cero="Por visita"),
    InlineField("transcript_max_lines", "Líneas máximas en Z1", "number",
                step=100, minimum=0, maximum=10000, default=0, entero=True, cero="Sin límite"),
    InlineField("suggestions_limit", "Sugerencias de /comandos", "number",
                step=1, minimum=3, maximum=8, default=5, entero=True),
    InlineField("show_icons", "Iconos en Z1", "choice", choices=_BOOL_CHOICES, default=True),
)
INLINE_CONFIG_BY_KEY = {field.clave: field for field in INLINE_CONFIG_FIELDS}


def inline_row(field: InlineField, value: object) -> str:
    """Fila `[n] etiqueta: valor` alineada a columna fija para Z2."""
    index = INLINE_CONFIG_FIELDS.index(field) + 1
    return f"    [{index}] {field.etiqueta:<26}: {field.display(value)}"
