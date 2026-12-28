"""Small deterministic text and identifier helpers."""

from __future__ import annotations

import re

TRUNCATION_MARKER = "…[truncated]"
REDACTION_MARKER = "[redacted]"

# Matches a T-SQL string or Unicode string literal, including embedded quotes
# written as ''. It is deliberately pattern based, not a SQL parser.
_LITERAL_RE = re.compile(r"(?:[Nn])?'(?:[^']|'')*'")


def redact_literals(text: str) -> str:
    """Replace string and Unicode string literals with a fixed marker.

    Pattern based: it handles ``'...'`` and ``N'...'`` with doubled quotes. It
    does not parse the SQL grammar, so an unusual literal form may survive.
    """
    if "'" not in text:
        return text
    return _LITERAL_RE.sub(REDACTION_MARKER, text)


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
