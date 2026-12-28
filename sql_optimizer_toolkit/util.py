"""Small deterministic text and identifier helpers."""

from __future__ import annotations

TRUNCATION_MARKER = "…[truncated]"
REDACTION_MARKER = "[redacted]"

_IDENTIFIER_CHARS = frozenset("_@#$")


def _is_identifier_char(char: str) -> bool:
    return char.isalnum() or char in _IDENTIFIER_CHARS


def _quoted_end(text: str, start: int, quote: str) -> int:
    """Return the index just past a quoted run with doubled-quote escapes."""
    index = start + 1
    while index < len(text):
        if text[index] == quote:
            if index + 1 < len(text) and text[index + 1] == quote:
                index += 2
            else:
                return index + 1
        else:
            index += 1
    return len(text)


def _bracket_end(text: str, start: int) -> int:
    index = start + 1
    while index < len(text):
        if text[index] == "]":
            if index + 1 < len(text) and text[index + 1] == "]":
                index += 2
            else:
                return index + 1
        else:
            index += 1
    return len(text)


def redact_literals(text: str, *, quoted_identifier: bool = True) -> str:
    """Replace comments, string literals, and optionally double-quoted literals.

    Handles ``'...'`` and ``N'...'`` with doubled quotes, ``--`` line comments,
    nested ``/* ... */`` block comments, bracket identifiers, and doubled quotes.
    Double-quoted values become literals only when ``quoted_identifier`` is
    false; otherwise they are kept as identifiers. Marker detection is pattern
    based, not a SQL parser, so an unusual form may survive.
    """
    if not text:
        return text
    if not ("'" in text or '"' in text or "/*" in text or "--" in text):
        return text

    out: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        unicode_literal = (
            char in "Nn"
            and index + 1 < length
            and text[index + 1] == "'"
            and (index == 0 or not _is_identifier_char(text[index - 1]))
        )
        if char == "'" or unicode_literal:
            start = index + 2 if unicode_literal else index + 1
            index = _quoted_end(text, start, "'")
            out.append(REDACTION_MARKER)
        elif char == '"' and not quoted_identifier:
            index = _quoted_end(text, index, '"')
            out.append(REDACTION_MARKER)
        elif char == '"':
            end = _quoted_end(text, index, '"')
            out.append(text[index:end])
            index = end
        elif char == "[":
            end = _bracket_end(text, index)
            out.append(text[index:end])
            index = end
        elif char == "-" and index + 1 < length and text[index + 1] == "-":
            end = index + 2
            while end < length and text[end] not in "\r\n":
                end += 1
            out.append(REDACTION_MARKER)
            if end < length:
                if text[end] == "\r" and end + 1 < length and text[end + 1] == "\n":
                    out.append("\r\n")
                    index = end + 2
                else:
                    out.append(text[end])
                    index = end + 1
            else:
                index = end
        elif char == "/" and index + 1 < length and text[index + 1] == "*":
            depth = 0
            end = index
            while end < length:
                if text.startswith("/*", end):
                    depth += 1
                    end += 2
                elif text.startswith("*/", end):
                    depth -= 1
                    end += 2
                    if depth == 0:
                        break
                else:
                    end += 1
            out.append(REDACTION_MARKER)
            index = end
        else:
            out.append(char)
            index += 1
    return "".join(out)


def truncate(text: str, limit: int, marker: str = TRUNCATION_MARKER) -> str:
    """Truncate to at most ``limit`` characters with a stable marker."""
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit <= len(marker):
        return text[:limit]
    return text[: limit - len(marker)] + marker


def strip_ident(value: str | None) -> str:
    token = (value or "").strip()
    if token.startswith("[") and token.endswith("]") and len(token) >= 2:
        return token[1:-1].replace("]]", "]")
    return token


def quote_ident(value: str) -> str:
    return "[" + strip_ident(value).replace("]", "]]") + "]"


def format_float(value: float | None, digits: int = 6) -> str:
    return "-" if value is None else f"{value:.{digits}f}"
