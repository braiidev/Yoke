"""Campos compartidos de formularios Z2 (InlineEdit): criterio único de gestos.

Un `InlineField` describe una fila `[n] etiqueta: valor` con su gesto:
`elegir` (discreto canónico), `rotar` (lista existente) o `escribir`
(texto, JSON, número o ruta). La vista solo traduce teclas a
`__form:<gesto>:<índice>`; toda la semántica de valores, opciones legibles,
parseo y validación vive acá, sin enumeraciones escritas a mano por comando ni
claves internas visibles.
"""
from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from typing import Callable

from .connection import mask_key
from .paths import resolve_path

BOOL_CHOICES: tuple[tuple[object, str], ...] = ((False, "No"), (True, "Sí"))
RISK_CHOICES: tuple[tuple[object, str], ...] = (
    ("read", "Lectura"),
    ("write", "Escritura"),
    ("exec", "Ejecución"),
    ("net", "Red"),
)
EFFORT_CHOICES: tuple[tuple[object, str], ...] = (
    ("none", "Ninguno"),
    ("low", "Bajo"),
    ("medium", "Medio"),
    ("high", "Alto"),
)
MODE_CHOICES: tuple[tuple[object, str], ...] = (
    ("manual", "Manual"),
    ("automatic", "Automática"),
)
_BOOL_CHOICES = BOOL_CHOICES
_EFFORTS = tuple(key for key, _ in EFFORT_CHOICES)
_RISKS = tuple(key for key, _ in RISK_CHOICES)


@dataclass(frozen=True)
class InlineField:
    clave: str
    etiqueta: str
    kind: str  # "choice" | "rotate" | "number" | "path" | "text" | "json"
    choices: tuple[tuple[object, str], ...] = ()
    step: int | float = 1
    minimum: int | float = 0
    maximum: int | float = 0
    default: object = None
    entero: bool = False
    unidad: str = ""
    cero: str = ""  # texto visible cuando el valor numérico es 0
    gesture: str = ""  # "elegir" | "rotar" | "escribir" (derivado si vacío)
    required: bool = False
    keep_on_empty: bool = False  # edición: Enter mantiene el valor actual
    empty_default: bool = False  # alta: Enter toma el default
    clear_on_dash: bool = False  # '-' limpia el valor
    json_kind: type | None = None
    validator: Callable[[object], str | None] | None = None
    suffix: str = ""  # aclaración del campo acotado, sin enumerar opciones
    masked: bool = False  # clave: nunca se muestra en claro en Z2

    @property
    def action(self) -> str:
        """Gesto canónico del campo, derivado del tipo cuando no se declara."""
        if self.gesture:
            return self.gesture
        if self.kind in ("choice", "rotate"):
            return "elegir" if self.kind == "choice" else "rotar"
        return "escribir"

    def display(self, value: object) -> str:
        if self.kind in ("choice", "rotate"):
            for canonical, label in self.choices:
                if canonical == value:
                    return label
            return "" if value is None else str(value)
        if self.kind == "path":
            return str(value) if value else "(path actual)"
        if self.kind == "json":
            return json.dumps(value, ensure_ascii=False, separators=(", ", ": ")) if value is not None else ""
        if self.kind == "text":
            if self.masked:
                return mask_key(str(value)) if value else "(sin clave)"
            return str(value) if value is not None else ""
        if self.cero and not value:
            return self.cero
        if self.unidad:
            return f"{_num(value, self.entero)} {self.unidad}"
        return _num(value, self.entero)

    def step_value(self, value: object, direction: int) -> tuple[object | None, bool]:
        """Devuelve `(nuevo valor, abrir campo)`; `direction` es +1 o -1."""
        if self.kind in ("path", "text", "json", "rotate"):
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
        if text == "-" and self.clear_on_dash:
            return "", None
        if self.kind in ("choice", "rotate"):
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
            path = resolve_path(text, base)
            if not path.is_dir():
                return None, "La ruta debe ser un directorio existente."
            return str(path), None
        if self.kind == "json":
            expected = self.json_kind or dict
            try:
                value = json.loads(text)
            except json.JSONDecodeError as exc:
                return None, f"JSON inválido: {exc}"
            if not isinstance(value, expected):
                kind = "objeto" if expected is dict else "lista"
                return None, f"Se esperaba un {kind} JSON."
            if self.validator is not None:
                error = self.validator(value)
                if error:
                    return None, error
            return value, None
        if self.kind == "text":
            if self.validator is not None:
                error = self.validator(text)
                if error:
                    return None, error
            return text, None
        kind = int if self.entero else float
        try:
            parsed = kind(text)
        except ValueError:
            return None, f"Se esperaba un número {'entero' if self.entero else 'decimal'}."
        if not self.minimum <= parsed <= self.maximum:
            return None, f"Fuera de rango: {self.minimum}–{self.maximum}."
        return parsed, None

    def field_prompt(self, value: object) -> str:
        """Rotulación acotada de Z3 cuando el campo requiere escritura."""
        suffix = f" {self.suffix}" if self.suffix else ""
        shown = self.display(value)
        if self.kind == "path":
            return f"  {self.etiqueta} [{shown}]{suffix} (vacío = path actual, '-' restaura): "
        if self.kind in ("choice", "rotate"):
            return f"  {self.etiqueta} [{shown}]{suffix} ('-' restaura): "
        if self.kind in ("text", "json"):
            hint = (
                "vacío mantiene" if self.keep_on_empty
                else "vacío sin nombre" if self.default == ""
                else "vacío cancela"
            )
            return f"  {self.etiqueta} [{shown}]{suffix} ({hint}, '-' restaura): "
        return f"  {self.etiqueta} [{shown}]{suffix} ({self.minimum}–{self.maximum}, '-' restaura): "

    def validate(self, value: object) -> str | None:
        """Validación final del formulario antes de guardar."""
        if self.required and (value is None or value == "" or value == [] or value == {}):
            return f"{self.etiqueta}: obligatorio."
        if self.validator is not None and value not in (None, ""):
            return self.validator(value)
        return None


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
    InlineField("default_mode", "Modo inicial", "choice", choices=MODE_CHOICES, default="manual"),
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
    InlineField("retry_mode", "Reintentos", "choice",
                choices=(("auto", "Automático"), ("manual", "Manual")),
                default="auto"),
)
INLINE_CONFIG_BY_KEY = {field.clave: field for field in INLINE_CONFIG_FIELDS}

# Campos canónicos compartidos por todos los formularios (una sola definición).
RISK_FIELD = InlineField("risk", "Riesgo", "choice", choices=RISK_CHOICES, default="read")
EFFORT_FIELD = InlineField("reasoning_effort", "Esfuerzo", "choice", choices=EFFORT_CHOICES, default="none")
MODE_FIELD = InlineField("mode", "Modo", "choice", choices=MODE_CHOICES, default="manual")

TOOL_NAME_FIELD = InlineField("name", "Nombre", "text", required=True)
TOOL_DESCRIPTION_FIELD = InlineField("description", "Descripción", "text", required=True)
TOOL_PARAMS_FIELD = InlineField("parameters", "Parámetros", "json", default={}, json_kind=dict)
TOOL_TAGS_FIELD = InlineField(
    "tags", "Etiquetas", "json", default=[], json_kind=list,
    validator=lambda value: "Las etiquetas deben ser una lista de textos."
    if not all(isinstance(tag, str) for tag in value) else None,
)
PROVIDER_NAME_FIELD = InlineField("name", "Nombre", "text", required=True)
PROVIDER_URL_FIELD = InlineField("dirección", "Dirección", "text", required=True)
PROVIDER_KEY_FIELD = InlineField(
    "api_key", "Clave", "text", default="", clear_on_dash=True, masked=True
)
SESSION_NAME_FIELD = InlineField("nombre", "Nombre", "text", default="")
CD_PATH_FIELD = InlineField("cwd", "Ruta", "path")
QUERY_FIELD = InlineField("query", "Buscar", "text")
MODEL_ID_FIELD = InlineField("model", "Modelo", "text", required=True)

ALL_FORM_FIELDS: tuple[InlineField, ...] = (
    *INLINE_CONFIG_FIELDS,
    RISK_FIELD, EFFORT_FIELD, MODE_FIELD,
    TOOL_NAME_FIELD, TOOL_DESCRIPTION_FIELD, TOOL_PARAMS_FIELD, TOOL_TAGS_FIELD,
    PROVIDER_URL_FIELD, PROVIDER_KEY_FIELD, SESSION_NAME_FIELD, CD_PATH_FIELD,
    QUERY_FIELD, MODEL_ID_FIELD,
)
FIELD_BY_LABEL = {_norm(field.etiqueta): field for field in ALL_FORM_FIELDS}
FIELD_BY_CANONICAL = {
    _norm(str(canonical)): label
    for field in ALL_FORM_FIELDS
    for canonical, label in field.choices
}


def inline_row(field: InlineField, value: object, index: int | None = None) -> str:
    """Fila `[n] etiqueta: valor` alineada a columna fija para Z2."""
    if index is None:
        index = INLINE_CONFIG_FIELDS.index(field) + 1
    return f"    [{index}] {field.etiqueta:<26}: {field.display(value)}"
