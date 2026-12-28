from __future__ import annotations

from sql_optimizer_toolkit.util import (
    REDACTION_MARKER,
    TRUNCATION_MARKER,
    format_float,
    quote_ident,
    redact_literals,
    strip_ident,
    truncate,
)


def test_redact_literals_handles_empty_and_escaped_quotes():
    assert redact_literals("ISNULL(x, '') = 'Jeff'") == (
        f"ISNULL(x, {REDACTION_MARKER}) = {REDACTION_MARKER}"
    )
    assert redact_literals("N'' + 'x'") == f"{REDACTION_MARKER} + {REDACTION_MARKER}"
    assert redact_literals("''''") == REDACTION_MARKER
    assert redact_literals("'it''s'") == REDACTION_MARKER
    assert redact_literals("'unclosed") == REDACTION_MARKER


def test_truncate_keeps_short_text():
    assert truncate("SELECT 1", 20) == "SELECT 1"


def test_truncate_adds_stable_marker():
    value = truncate("x" * 100, 20)
    assert len(value) == 20
    assert value.endswith(TRUNCATION_MARKER)


def test_truncate_tiny_limit_is_bounded():
    assert truncate("abcdef", 3) == "abc"
    assert truncate("abcdef", 0) == ""


def test_identifiers_round_trip_and_escape():
    assert strip_ident("[Order Details]") == "Order Details"
    assert strip_ident("[a]]b]") == "a]b"
    assert quote_ident("a]b") == "[a]]b]"
    assert quote_ident("Order Details") == "[Order Details]"


def test_format_float_is_fixed_precision():
    assert format_float(None) == "-"
    assert format_float(1.23456, 2) == "1.23"
    assert format_float(2.0, 6) == "2.000000"
