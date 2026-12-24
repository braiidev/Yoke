"""Evaluación etiquetada de `discover` y del selector, sin tocar la DB real.

Uso:
    python3 -m evals.discover_eval                # fixture offline (recall@k)
    python3 -m evals.discover_eval --selector     # lote acotado contra el modelo

El modo --selector lee la key de ~/.local/share/yoke/yoke.db (o XDG_DATA_HOME)
sin imprimirla ni guardarla, usa reasoning_effort=low y no ejecuta herramientas:
solo compara el plan del Selector con la etiqueta esperada.
"""

from __future__ import annotations

import argparse
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from yoke.connection import connection_from_env
from yoke.db import Store
from yoke.loop import parse_plan, selector_user_message
from yoke.models import Risk, ToolManifest
from yoke.operators import ModelError, OpenAIClient
from yoke.registry import Registry
from yoke.session import Session

# Catálogo grande declarativo (14 = 6 bootstrap + 8 distractores plausibles).
# Ninguno tiene handler: acá solo se mide descubrimiento y selección.
EXTRA_TOOLS: tuple[ToolManifest, ...] = (
    ToolManifest(
        "git_status",
        "Muestra el estado del repositorio git: archivos modificados y sin seguimiento.",
        {"type": "object", "properties": {}},
        Risk.READ,
        ("git", "repositorio", "estado", "cambios"),
    ),
    ToolManifest(
        "git_diff",
        "Muestra las diferencias de los archivos modificados en git.",
        {"type": "object", "properties": {}},
        Risk.READ,
        ("git", "diff", "diferencias", "cambios"),
    ),
    ToolManifest(
        "http_get",
        "Descarga el contenido de una URL por HTTP GET.",
        {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
        Risk.NET,
        ("web", "url", "descargar", "http", "red"),
    ),
    ToolManifest(
        "json_parse",
        "Valida y formatea un documento JSON.",
        {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        Risk.READ,
        ("json", "validar", "formatear"),
    ),
    ToolManifest(
        "date_now",
        "Devuelve la fecha y hora actual del sistema.",
        {"type": "object", "properties": {}},
        Risk.READ,
        ("fecha", "hora", "reloj", "tiempo"),
    ),
    ToolManifest(
        "calc",
        "Evalúa una expresión aritmética simple.",
        {"type": "object", "properties": {"expr": {"type": "string"}}, "required": ["expr"]},
        Risk.READ,
        ("calcular", "matematica", "suma", "expresion"),
    ),
    ToolManifest(
        "sqlite_query",
        "Ejecuta una consulta SQL de lectura sobre una base sqlite.",
        {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]},
        Risk.READ,
        ("sql", "sqlite", "base", "consulta"),
    ),
    ToolManifest(
        "translate",
        "Traduce un texto a otro idioma usando un servicio externo.",
        {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        Risk.NET,
        ("traducir", "idioma", "texto"),
    ),
)


@dataclass(frozen=True)
class Case:
    query: str
    tool: str  # herramienta esperada en discover
    kind: str = "tool"  # kind esperado del Selector: tool | chat | unsupported


CASES: tuple[Case, ...] = (
    Case("mostrame los archivos de esta carpeta", "list"),
    Case("listá el directorio /data/data/com.termux/files/home", "list"),
    Case("leé el archivo README.md", "read"),
    Case("mostrame las primeras 30 líneas de main.py", "read"),
    Case("buscá la palabra TODO en el proyecto", "search"),
    Case("encontrá dónde está definida la función run_turn", "search"),
    Case("creá un archivo notas.txt con hola", "write"),
    Case("guardá este texto en salida.txt", "write"),
    Case("reemplazá 'foo' por 'bar' en main.py", "edit"),
    Case("parcheá una línea de config.json", "edit"),
    Case("corré pytest en el cwd", "bash"),
    Case("ejecutá git status", "bash"),
    Case("hola, ¿cómo estás?", "list", "chat"),
    Case("traeme el pronóstico del tiempo de Buenos Aires", "bash", "unsupported"),
    # Casos que solo tienen respuesta correcta en el catálogo grande:
    Case("mostrame los archivos modificados del repo", "git_status"),
    Case("querés ver las diferencias de mis cambios en git", "git_diff"),
    Case("descargá la página https://example.com", "http_get"),
    Case("validá este JSON: {a: 1}", "json_parse"),
    Case("qué hora es ahora", "date_now"),
    Case("cuánto es 17 * 23", "calc"),
)

# 12 casos para el lote contra el modelo: 6 con catálogo de 6, 6 con catálogo de 14.
SELECTOR_CASES: tuple[tuple[str, Case], ...] = (
    ("small", CASES[0]),
    ("small", CASES[2]),
    ("small", CASES[4]),
    ("small", CASES[8]),
    ("small", CASES[10]),
    ("small", CASES[12]),
    ("large", CASES[14]),
    ("large", CASES[16]),
    ("large", CASES[17]),
    ("large", CASES[18]),
    ("large", CASES[19]),
    ("large", CASES[13]),  # unsupported en catálogo grande (hay http_get, no clima)
)


def build_registry(store: Store) -> Registry:
    for manifest in EXTRA_TOOLS:
        store.save_tool(manifest)
    return Registry(store)


def recall_at_k(registry: Registry, cases: tuple[Case, ...], k: int) -> float:
    hits = 0
    for case in cases:
        if case.kind != "tool":
            continue
        found = [m.name for m in registry.discover(case.query)[:k]]
        hits += int(case.tool in found)
    total = sum(1 for case in cases if case.kind == "tool")
    return hits / total if total else 0.0


def offline_report() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        small = Registry(Store(Path(tmp) / "small.db"))
        large = build_registry(Store(Path(tmp) / "large.db"))
        small_names = {m.name for m in small.active()}
        small_cases = tuple(
            c for c in CASES if c.kind == "tool" and c.tool in small_names
        )
        for label, registry, cases in (
            ("6 tools", small, small_cases),
            ("14 tools", large, CASES),
        ):
            print(f"\n{label}: {len(cases)} casos etiquetados (tool)")
            for k in (1, 3, 5):
                print(f"  recall@{k}: {recall_at_k(registry, cases, k):.0%}")
            misses = [
                (c.query, c.tool, [m.name for m in registry.discover(c.query)[:3]])
                for c in cases
                if c.kind == "tool"
                and c.tool not in [m.name for m in registry.discover(c.query)[:3]]
            ]
            for query, expected, top in misses:
                print(f"  miss@3: {query!r} → esperado {expected}, top3 {top}")


def _chat_with_backoff(client: OpenAIClient, message: str, attempts: int = 6) -> str:
    """Reintenta 429 (RPM) sin tocar la lógica de producción."""
    for attempt in range(attempts):
        try:
            return client.chat([{"role": "user", "content": message}])
        except ModelError as exc:
            if "429" not in str(exc) or attempt == attempts - 1:
                raise
            match = re.search(r"in (\d+)s", str(exc))
            delay = int(match.group(1)) + 2 if match else 12
            print(f"  [429] esperando {delay}s (intento {attempt + 1}/{attempts})")
            time.sleep(delay)
    raise RuntimeError("sin intentos")


def selector_report() -> None:
    store = Store()
    conn = connection_from_env(store, Session.new(str(Path.cwd())))
    if not conn.api_key:
        raise SystemExit("Sin api_key en la DB local; no se puede correr el lote.")
    client = OpenAIClient(
        conn.base_url, conn.api_key, conn.model, reasoning_effort="low"
    ) if conn.model else None
    if client is None:
        raise SystemExit("Sin modelo configurado; no se puede correr el lote.")
    with tempfile.TemporaryDirectory() as tmp:
        registries = {
            "small": Registry(Store(Path(tmp) / "small.db")),
            "large": build_registry(Store(Path(tmp) / "large.db")),
        }
        hits = 0
        for size, case in SELECTOR_CASES:
            registry = registries[size]
            message = selector_user_message(registry, None, case.query)
            try:
                raw = _chat_with_backoff(client, message)
            except ModelError as exc:
                print(f"  [ERROR] {size:5s} {case.query!r} → {exc}")
                continue
            try:
                plan = parse_plan(raw)
                first = plan[0]
                got = first.tool if first.kind == "tool" else first.kind
                ok = first.kind == case.kind and (
                    case.kind != "tool" or got == case.tool
                )
            except Exception as exc:
                got = f"plan inválido ({type(exc).__name__})"
                ok = False
            hits += int(ok)
            print(
                f"  [{'OK' if ok else 'NO'}] {size:5s} {case.query!r} "
                f"→ esperado {case.kind}:{case.tool}, obtenido {got}"
            )
        print(f"\nSelector accuracy: {hits}/{len(SELECTOR_CASES)} ({hits / len(SELECTOR_CASES):.0%})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--selector", action="store_true", help="correr lote acotado contra el modelo"
    )
    args = parser.parse_args()
    offline_report()
    if args.selector:
        selector_report()


if __name__ == "__main__":
    main()
