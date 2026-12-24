from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

BASH_TIMEOUT = 60
MAX_OUTPUT = 8000
ANSI_ESCAPES = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))"
)


def _strip_ansi(text: str) -> str:
    """Quita secuencias de escape ANSI (colores, títulos) de salidas de shell."""
    return ANSI_ESCAPES.sub("", text)


class ToolError(Exception):
    pass


def _resolve(cwd: str, path: str) -> Path:
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = Path(cwd) / candidate
    return candidate.resolve()


def execute(name: str, args: dict, cwd: str) -> str:
    if name == "read":
        return _read(args, cwd)
    if name == "write":
        return _write(args, cwd)
    if name == "edit":
        return _edit(args, cwd)
    if name == "bash":
        return _bash(args, cwd)
    if name == "search":
        return _search(args, cwd)
    if name == "list":
        return _list(args, cwd)
    raise ToolError(f"Herramienta no implementada: {name}")


def _read(args: dict, cwd: str) -> str:
    raw_path = args.get("path")
    if not raw_path:
        raise ToolError("Falta el argumento path.")
    path = _resolve(cwd, str(raw_path))
    if not path.is_file():
        raise ToolError(f"No es un archivo: {path}")
    offset = max(1, int(args.get("offset") or 1))
    limit = min(5000, max(1, int(args.get("limit") or 2000)))
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ToolError(f"No se pudo leer {path}: {exc}") from exc
    lines = text.splitlines()
    chunk = lines[offset - 1 : offset - 1 + limit]
    if not chunk:
        return f"{path} (sin líneas en el rango pedido; total {len(lines)})"
    end = offset + len(chunk) - 1
    header = f"{path} (líneas {offset}-{end} de {len(lines)})\n"
    return header + "\n".join(chunk)


def _write(args: dict, cwd: str) -> str:
    raw_path = args.get("path")
    if not raw_path:
        raise ToolError("Falta el argumento path.")
    if "content" not in args:
        raise ToolError("Falta el argumento content.")
    content = str(args["content"])
    path = _resolve(cwd, str(raw_path))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    except OSError as exc:
        raise ToolError(f"No se pudo escribir {path}: {exc}") from exc
    return f"Escrito {path} ({len(content)} caracteres)."


def _edit(args: dict, cwd: str) -> str:
    raw_path = args.get("path")
    if not raw_path:
        raise ToolError("Falta el argumento path.")
    old = args.get("old")
    if not old:
        raise ToolError("Falta o está vacío el argumento old.")
    if "new" not in args:
        raise ToolError("Falta el argumento new.")
    path = _resolve(cwd, str(raw_path))
    if not path.is_file():
        raise ToolError(f"No es un archivo: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ToolError(f"No se pudo leer {path}: {exc}") from exc
    old = str(old)
    count = text.count(old)
    if count == 0:
        raise ToolError("El texto old no aparece en el archivo.")
    if count > 1:
        raise ToolError(f"El texto old aparece {count} veces; debe ser único.")
    try:
        path.write_text(text.replace(old, str(args["new"]), 1), encoding="utf-8")
    except OSError as exc:
        raise ToolError(f"No se pudo escribir {path}: {exc}") from exc
    return f"Editado {path}: 1 reemplazo."


def _bash(args: dict, cwd: str) -> str:
    command = str(args.get("command") or "").strip()
    if not command:
        raise ToolError("Falta el argumento command.")
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=BASH_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"Timeout de {BASH_TIMEOUT}s ejecutando: {command}") from exc
    except OSError as exc:
        raise ToolError(f"No se pudo ejecutar: {exc}") from exc
    output = _strip_ansi(((proc.stdout or "") + (proc.stderr or "")).strip())
    if len(output) > MAX_OUTPUT:
        output = output[:MAX_OUTPUT] + "\n(truncado)"
    detail = f"código: {proc.returncode}\n{output or '(sin salida)'}"
    if proc.returncode != 0:
        # Un código de salida no cero es fallo de ejecución, no éxito del plan.
        # Se conservan código y stdout/stderr reales para el humanizador.
        raise ToolError(detail)
    return detail


def _search(args: dict, cwd: str) -> str:
    query = str(args.get("query") or "").strip()
    if not query:
        raise ToolError("Falta el argumento query.")
    target = _resolve(cwd, str(args.get("path") or "."))
    if target.is_file():
        root = target.parent
        single: Path | None = target
    elif target.is_dir():
        root = target
        single = None
    else:
        raise ToolError(f"No existe: {target}")
    needle = query.lower()
    skip = {".git", "__pycache__", ".venv", "venv", "node_modules"}
    hits: list[str] = []

    def scan(file_path: Path) -> bool:
        try:
            if file_path.stat().st_size > 1_000_000:
                return False
            text = file_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False
        for number, line in enumerate(text.splitlines(), 1):
            if needle in line.lower():
                try:
                    rel = file_path.relative_to(root)
                except ValueError:
                    rel = file_path
                hits.append(f"{rel}:{number}: {line.strip()[:200]}")
                if len(hits) >= 100:
                    return True
        return False

    truncated = False
    if single is not None:
        truncated = scan(single)
    else:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip]
            for filename in filenames:
                if scan(Path(dirpath) / filename):
                    truncated = True
                    break
            if truncated:
                break
    count = len(hits)
    header = f"{count} coincidencia" if count == 1 else f"{count} coincidencias"
    if truncated:
        header += " (truncado a 100)"
    if not hits:
        return header
    return header + "\n" + "\n".join(hits)


def _list(args: dict, cwd: str) -> str:
    target = _resolve(cwd, str(args.get("path") or "."))
    if not target.is_dir():
        raise ToolError(f"No es un directorio: {target}")
    try:
        entries = sorted(
            target.iterdir(), key=lambda path: (not path.is_dir(), path.name.lower())
        )
    except OSError as exc:
        raise ToolError(f"No se pudo listar {target}: {exc}") from exc
    if not entries:
        return f"{target} (vacío)"
    lines = [f"{path.name}/" if path.is_dir() else path.name for path in entries]
    return f"{target} ({len(entries)} entradas)\n" + "\n".join(lines)
