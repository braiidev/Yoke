"""Rutas de Yoke: resolución relativa al path de la sesión y Tab en Z3."""
from __future__ import annotations

import os
from pathlib import Path

CD_PREFIX = "/cd "


def resolve_path(raw: str, cwd: str | None = None) -> Path:
    """Resuelve una ruta escrita por el usuario contra el path de la sesión."""
    text = raw.strip()
    expanded = Path(text).expanduser()
    if expanded.is_absolute():
        return expanded.resolve()
    return (Path(cwd or os.getcwd()) / expanded).resolve()


def path_completions(text: str, cwd: str | None = None) -> list[str]:
    """Candidatos de ruta para reemplazar `text` en Z3 (Tab).

    Acepta el argumento de `/cd ` y el valor de un campo `ruta:`, y devuelve
    el texto completo a escribir (incluido `"/cd "` cuando corresponde). Las
    rutas relativas se listan desde `cwd` (path de la sesión) y los directorios
    terminan en `/`. Sin coincidencias devuelve `[]` sin inventar rutas.
    """
    prefix = ""
    if text.startswith(CD_PREFIX):
        prefix, text = CD_PREFIX, text[len(CD_PREFIX) :]
    if not text:
        dir_text, name = "", ""
    elif text == "~":
        dir_text, name = "~/", ""
    elif text in {".", ".."}:
        dir_text, name = text + "/", ""
    elif text.endswith("/"):
        dir_text, name = text, ""
    else:
        dir_text, name = os.path.split(text)
    expanded = text.startswith("~")
    if dir_text:
        directory = Path(dir_text).expanduser()
        if not directory.is_absolute():
            directory = (Path(cwd or os.getcwd()) / directory).resolve()
    else:
        directory = Path(cwd or os.getcwd())
    try:
        entries = sorted(os.scandir(directory), key=lambda entry: entry.name.lower())
    except OSError:
        return []
    matches: list[str] = []
    for entry in entries:
        if name and not entry.name.startswith(name):
            continue
        if not name and entry.name.startswith("."):
            continue
        suffix = "/" if entry.is_dir(follow_symlinks=True) else ""
        head = (dir_text if dir_text.endswith("/") else dir_text + "/") if dir_text else ""
        if not head and expanded:
            head = "~/"
        matches.append(prefix + head + entry.name + suffix)
    return matches
