"""Small deterministic text and identifier helpers."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

TRUNCATION_MARKER = "…[truncated]"
REDACTION_MARKER = "[redacted]"

_IDENTIFIER_CHARS = frozenset("_@#$")


def _is_identifier_char(char: str) -> bool:
    return char.isalnum() or char in _IDENTIFIER_CHARS


def _quoted_end(text: str, start: int, quote: str) -> int | None:
    """Return the index just past a quoted run, or None when unclosed."""
    index = start + 1
    while index < len(text):
        if text[index] == quote:
            if index + 1 < len(text) and text[index + 1] == quote:
                index += 2
            else:
                return index + 1
        else:
            index += 1
    return None


def _bracket_end(text: str, start: int) -> int | None:
    index = start + 1
    while index < len(text):
        if text[index] == "]":
            if index + 1 < len(text) and text[index + 1] == "]":
                index += 2
            else:
                return index + 1
        else:
            index += 1
    return None


def _is_digit(char: str) -> bool:
    return "0" <= char <= "9"


def _is_currency_symbol(char: str) -> bool:
    return unicodedata.category(char) == "Sc"


def _is_money_start(text: str, index: int) -> bool:
    if index > 0 and _is_identifier_char(text[index - 1]):
        return False
    char = text[index]
    if char in "+-":
        return index + 1 < len(text) and _is_currency_symbol(text[index + 1])
    return _is_currency_symbol(char)


def _money_end(text: str, start: int) -> int | None:
    index = start
    if text[index] in "+-":
        index += 1
    if index >= len(text) or not _is_currency_symbol(text[index]):
        return None
    index += 1
    if index < len(text) and text[index] in "+-":
        index += 1
    digits = 0
    while index < len(text):
        if _is_digit(text[index]):
            digits += 1
            index += 1
        elif text[index] in ".," and index + 1 < len(text) and _is_digit(text[index + 1]):
            index += 1
        else:
            break
    return index if digits else None


def _is_number_start(text: str, index: int) -> bool:
    if index > 0 and _is_identifier_char(text[index - 1]):
        return False
    char = text[index]
    return _is_digit(char) or (
        char == "." and index + 1 < len(text) and _is_digit(text[index + 1])
    )


def _number_end(text: str, start: int) -> int:
    if (
        text.startswith(("0x", "0X"), start)
        and start + 2 < len(text)
        and text[start + 2] in "0123456789abcdefABCDEF"
    ):
        end = start + 2
        while end < len(text) and text[end] in "0123456789abcdefABCDEF":
            end += 1
        return end

    end = start
    if text[end] == ".":
        end += 1
        while end < len(text) and _is_digit(text[end]):
            end += 1
    else:
        while end < len(text) and _is_digit(text[end]):
            end += 1
        if end < len(text) and text[end] == ".":
            end += 1
            while end < len(text) and _is_digit(text[end]):
                end += 1
    if end < len(text) and text[end] in "eE":
        exponent = end + 1
        if exponent < len(text) and text[exponent] in "+-":
            exponent += 1
        if exponent < len(text) and _is_digit(text[exponent]):
            end = exponent
            while end < len(text) and _is_digit(text[end]):
                end += 1
    return end


def redact_literals(
    text: str, *, quoted_identifier: bool = True, redact_numbers: bool = True
) -> str:
    """Replace comments, string literals, and numeric literals.

    Handles ``'...'`` and ``N'...'`` with doubled quotes, ``--`` line comments,
    nested ``/* ... */`` block comments, bracket identifiers, and doubled quotes.
    Double-quoted values become literals only when ``quoted_identifier`` is
    false; otherwise they are kept as identifiers. When ``redact_numbers`` is
    true (the default), integer, decimal, exponent, and ``0x`` hex literals are
    replaced unless they are part of an identifier or a bracketed name.
    Detection is pattern based, not a SQL parser, so an unusual form may survive.

    An unclosed bracket or double-quoted identifier switches the rest of the
    text to literal-redaction mode, so a malformed quote cannot hide later
    literals or comments.
    """
    if not text:
        return text

    out: list[str] = []
    index = 0
    length = len(text)
    fallback = False
    while index < length:
        char = text[index]
        unicode_literal = (
            char in "Nn"
            and index + 1 < length
            and text[index + 1] == "'"
            and (index == 0 or not _is_identifier_char(text[index - 1]))
        )
        if char == "'" or unicode_literal:
            start = index + 1 if unicode_literal else index
            end = _quoted_end(text, start, "'")
            out.append(REDACTION_MARKER)
            index = length if end is None else end
        elif char == '"' and (not quoted_identifier or fallback):
            end = _quoted_end(text, index, '"')
            out.append(REDACTION_MARKER)
            index = length if end is None else end
        elif char == '"':
            end = _quoted_end(text, index, '"')
            if end is None:
                fallback = True
                out.append(REDACTION_MARKER)
                index += 1
            else:
                out.append(text[index:end])
                index = end
        elif char == "[":
            if fallback:
                out.append(char)
                index += 1
                continue
            end = _bracket_end(text, index)
            if end is None:
                fallback = True
                out.append(char)
                index += 1
            else:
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
        elif redact_numbers and _is_money_start(text, index):
            end = _money_end(text, index)
            if end is None:
                out.append(char)
                index += 1
            else:
                out.append(REDACTION_MARKER)
                index = end
        elif redact_numbers and _is_number_start(text, index):
            index = _number_end(text, index)
            out.append(REDACTION_MARKER)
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


# Line breaks become a space; other controls, surrogates and reordering marks are escaped.
_BREAKS = re.compile("[\t\n\v\f\r\x1c-\x1e\x85\u2028\u2029]+")
_BIDI_CONTROLS = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


def printable(text: str) -> str:
    """One safe line: file names and plan content are untrusted."""

    return "".join(
        char.encode("unicode_escape").decode("ascii")
        if unicodedata.category(char) in {"Cc", "Cs"} or char in _BIDI_CONTROLS
        else char
        for char in _BREAKS.sub(" ", text)
    )


def printable_values(value: Any) -> Any:
    """``value`` with every string in it made printable."""

    if isinstance(value, str):
        return printable(value)
    if isinstance(value, dict):
        return {key: printable_values(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [printable_values(item) for item in value]
    return value
