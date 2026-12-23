"""Small deterministic text and identifier helpers."""

from __future__ import annotations

TRUNCATION_MARKER = "…[truncated]"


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
