"""Renderizado Markdown puro para Zona 1 (sin estado ni E/S).

Devuelve filas de segmentos `(texto, estilo)` para que `CursesView` dibuje cada
segmento con el atributo de la paleta activa. El texto original nunca se muta:
ni `transcript`, ni `session.messages`, ni el historial guardado en disco.
"""
from __future__ import annotations

import re

_INLINE_RE = re.compile(
    r"(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^\n_]+__|\*[^*\n]+\*|_[^_\n]+_)"
)
_FENCE_RE = re.compile(r"^\s*```")
_HEADING_RE = re.compile(r"^\s*(#{1,6})\s+(.*?)\s*#*\s*$")
_RULE_RE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_BULLET_RE = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_QUOTE_RE = re.compile(r"^\s*>\s?(.*)$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$")


def _merge(spans: list[tuple[str, str]]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for text, style in spans:
        if not text:
            continue
        if out and out[-1][1] == style:
            out[-1] = (out[-1][0] + text, style)
        else:
            out.append((text, style))
    return out


def _inline(text: str, style: str, base: str = "response") -> list[tuple[str, str]]:
    """Convierte `**negrita**`, `*cursiva*` y `` `código` `` en segmentos."""
    spans: list[tuple[str, str]] = []
    pos = 0
    for match in _INLINE_RE.finditer(text):
        if match.start() > pos:
            spans.append((text[pos : match.start()], style))
        token = match.group(1)
        if token.startswith("`"):
            spans.append((token[1:-1], "md_code"))
        elif token.startswith("**") or token.startswith("__"):
            spans.extend(_inline(token[2:-2], "md_bold", base))
        else:
            spans.extend(_inline(token[1:-1], "md_italic", base))
        pos = match.end()
    if pos < len(text):
        spans.append((text[pos:], style))
    return _merge(spans)


def _chars_as_spans(chars: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return _merge([(ch, style) for ch, style in chars])


def _trim(spans: list[tuple[str, str]]) -> list[tuple[str, str]]:
    out = _merge(spans)
    while out and out[-1][0].endswith(" "):
        text = out[-1][0].rstrip(" ")
        if text:
            out[-1] = (text, out[-1][1])
        else:
            out.pop()
    return out


def _wrap_spans(
    spans: list[tuple[str, str]],
    width: int,
    first_prefix: list[tuple[str, str]] | None = None,
    cont_prefix: list[tuple[str, str]] | None = None,
) -> list[list[tuple[str, str]]]:
    """Envuelve segmentos conservando estilos, sin cortar palabras ni perder texto."""
    first_prefix = first_prefix or []
    cont_prefix = cont_prefix or []
    chars = [(ch, style) for text, style in spans for ch in text]
    tokens: list[list[tuple[str, str]]] = []
    word: list[tuple[str, str]] = []
    for item in chars:
        if item[0] == " ":
            if word:
                tokens.append(word)
                word = []
            tokens.append([item])
        else:
            word.append(item)
    if word:
        tokens.append(word)

    rows: list[list[tuple[str, str]]] = []
    current = list(first_prefix)
    length = sum(len(text) for text, _ in current)
    pending_space = False

    def _flush() -> None:
        nonlocal current, length, pending_space
        rows.append(_trim(current))
        current = list(cont_prefix)
        length = sum(len(text) for text, _ in current)
        pending_space = False

    for token in tokens:
        is_space = len(token) == 1 and token[0][0] == " "
        if is_space:
            pending_space = True
            continue
        needed = (1 if pending_space and current else 0) + len(token)
        if current and length + needed > width:
            _flush()
        if pending_space and current:
            current.append((" ", token[0][1]))
            length += 1
            pending_space = False
        offset = 0
        while offset < len(token):
            budget = max(1, width - length)
            chunk = token[offset : offset + budget]
            current.extend(chunk)
            length += len(chunk)
            offset += len(chunk)
            if offset < len(token):
                _flush()
    if current:
        rows.append(_trim(current))
    return rows or [[]]


def _wrap_literal(text: str, width: int, style: str) -> list[list[tuple[str, str]]]:
    """Envuelve texto literal preservando todos los espacios (bloques de código)."""
    if not text:
        return [[("", style)]]
    prefix = "  "
    body = text
    rows: list[list[tuple[str, str]]] = []
    offset = 0
    while True:
        budget = max(1, width - len(prefix))
        rows.append([(prefix, style), (body[offset : offset + budget], style)])
        offset += budget
        if offset >= len(body):
            break
        prefix = "  "
    return rows


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _plain_wrap(text: str, width: int) -> list[str]:
    if not text:
        return [""]
    return [text[i : i + width] for i in range(0, len(text), width)] or [""]


def _table_rows(
    header: list[str], bodies: list[list[str]], width: int, unicode_ok: bool, base: str
) -> list[list[tuple[str, str]]]:
    sep = " │ " if unicode_ok else " | "
    cols = max([len(header), *(len(row) for row in bodies)])
    header += [""] * (cols - len(header))
    bodies = [row + [""] * (cols - len(row)) for row in bodies]
    avail = width - len(sep) * (cols - 1)
    if avail < cols:
        # Terminal demasiado angosta: una celda por fila, sin truncar nada.
        rows: list[list[tuple[str, str]]] = []
        for label, row in [("encabezado", header), *[("fila", r) for r in bodies]]:
            for index, cell in enumerate(row):
                for part in _wrap_spans(_inline(cell, base), width, [(f"{label} {index + 1}: ", "md_table_head" if label == "encabezado" else "md_table")]):
                    rows.append(part)
        return rows

    maximum = [max(len(row[index]) for row in [header, *bodies]) for index in range(cols)]
    sizes = [min(maximum[index], max(1, avail // cols)) for index in range(cols)]
    leftover = avail - sum(sizes)
    while leftover > 0:
        grown = False
        for index in range(cols):
            if leftover and sizes[index] < maximum[index]:
                sizes[index] += 1
                leftover -= 1
                grown = True
        if not grown:
            break

    def _emit(row: list[str], style: str) -> list[list[tuple[str, str]]]:
        wrapped = [_plain_wrap(row[index], sizes[index]) for index in range(cols)]
        height = max(len(parts) for parts in wrapped)
        out: list[list[tuple[str, str]]] = []
        for line_no in range(height):
            cells = [wrapped[index][min(line_no, len(wrapped[index]) - 1)] for index in range(cols)]
            padded = [cells[index].ljust(sizes[index]) for index in range(cols)]
            out.append([(sep.join(padded), style)])
        return out

    rows = _emit(header, "md_table_head")
    for row in bodies:
        rows.extend(_emit(row, "md_table"))
    return rows


def render_markdown(
    text: str, width: int, unicode_ok: bool = True, base: str = "response"
) -> list[list[tuple[str, str]]]:
    """Renderiza Markdown a filas de segmentos `(texto, estilo)` sin truncar."""
    width = max(1, int(width))
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    rows: list[list[tuple[str, str]]] = []
    fence = False
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if _FENCE_RE.match(line):
            fence = not fence
            i += 1
            continue
        if fence:
            rows.extend(_wrap_literal(line, width, "md_code"))
            i += 1
            continue
        if line.lstrip().startswith("|"):
            j = i
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                j += 1
            block = [lines[k] for k in range(i, j)]
            has_sep = any(_TABLE_SEP_RE.match(item) and "-" in item for item in block)
            if has_sep and len(block) >= 2:
                cells = [_cells(item) for item in block if not (_TABLE_SEP_RE.match(item) and "-" in item)]
                if cells:
                    rows.extend(_table_rows(cells[0], cells[1:], width, unicode_ok, base))
                    i = j
                    continue
        if not line.strip():
            if rows and rows[-1]:
                rows.append([])
            i += 1
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            if rows and rows[-1]:
                rows.append([])
            spans = _inline(heading.group(2).strip(), "md_heading", base)
            rows.extend(_wrap_spans(spans, width))
            i += 1
            continue
        if _RULE_RE.match(line):
            char = "─" if unicode_ok else "-"
            rows.append([(char * width, "md_rule")])
            i += 1
            continue
        bullet = _BULLET_RE.match(line)
        if bullet:
            indent = min(4, len(bullet.group(1)))
            marker = bullet.group(2)
            symbol = ("•" if unicode_ok else "-") if marker in ("-", "*", "+") else marker
            prefix = " " * indent + symbol + " "
            cont = " " * (indent + 2)
            spans = _inline(bullet.group(3), base, base)
            rows.extend(
                _wrap_spans(
                    spans,
                    width,
                    [(prefix, "md_list")],
                    [(cont, base)],
                )
            )
            i += 1
            continue
        quote = _QUOTE_RE.match(line)
        if quote:
            prefix = ("  │ " if unicode_ok else "  | ")
            spans = _inline(quote.group(1), "md_italic", base)
            rows.extend(_wrap_spans(spans, width, [(prefix, "md_italic")], [(prefix, "md_italic")]))
            i += 1
            continue
        spans = _inline(line.strip(), base, base)
        rows.extend(_wrap_spans(spans, width, cont_prefix=[("  ", base)]))
        i += 1
    while rows and not rows[-1]:
        rows.pop()
    return rows
