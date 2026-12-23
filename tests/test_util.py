from __future__ import annotations

from sql_optimizer_toolkit.util import (
    TRUNCATION_MARKER,
    format_float,
    quote_ident,
    strip_ident,
    truncate,
)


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
