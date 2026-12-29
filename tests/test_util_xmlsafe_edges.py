from __future__ import annotations

import pytest

from sql_optimizer_toolkit.util import (
    REDACTION_MARKER,
    TRUNCATION_MARKER,
    format_float,
    quote_ident,
    redact_literals,
    strip_ident,
    truncate,
)
from sql_optimizer_toolkit.xmlsafe import (
    PlanError,
    XmlLimits,
    load_plan_xml,
    local_name,
)

M = REDACTION_MARKER
MINIMAL_PLAN = b"<ShowPlanXML/>"


def test_public_marker_constants_are_stable():
    assert REDACTION_MARKER == "[redacted]"
    assert TRUNCATION_MARKER == "…[truncated]"


def test_truncate_keeps_text_at_and_below_the_limit():
    assert truncate("abcdef", 6) == "abcdef"
    assert truncate("abcdef", 7) == "abcdef"
    assert truncate("abcdef", 5) == "abcde"
    assert truncate("", 5) == ""


def test_truncate_marker_boundaries_are_exact_lengths():
    long_text = "abcdefghijklmnopqrstuvwxyz"
    marker_len = len(TRUNCATION_MARKER)

    at_marker = truncate(long_text, marker_len)
    assert at_marker == long_text[:marker_len]
    assert len(at_marker) == marker_len

    just_over_marker = truncate(long_text, marker_len + 1)
    assert just_over_marker == long_text[:1] + TRUNCATION_MARKER
    assert len(just_over_marker) == marker_len + 1

    custom = truncate(long_text, 5, marker="...")
    assert custom == "ab..."
    assert len(custom) == 5

    empty_marker = truncate(long_text, 5, marker="")
    assert empty_marker == "abcde"

    marker_longer_than_limit = truncate(long_text, 2, marker="[...]")
    assert marker_longer_than_limit == "ab"


def test_truncate_nonpositive_limits_return_empty():
    for limit in (0, -1, -100):
        assert truncate("abcdef", limit) == ""


def test_redact_literals_empty_and_plain_text_are_unchanged():
    assert redact_literals("") == ""
    assert redact_literals("   \t\n") == "   \t\n"
    assert redact_literals("SELECT col FROM dbo.Table") == "SELECT col FROM dbo.Table"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("'secret'", M),
        ("'it''s'", M),
        ("''''", M),
        ("''", M),
        ("'unclosed", M),
        ("N'secret'", M),
        ("n'x'", M),
        ("N''", M),
        ("N'it''s'", M),
        ("(N'x')", f"({M})"),
        ("XN'x'", f"XN{M}"),
        ("1N'x'", f"{M}N{M}"),
        ("N'secret' + 'other'", f"{M} + {M}"),
    ],
)
def test_redact_literals_string_and_unicode_literals(text, expected):
    assert redact_literals(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1", M),
        ("123456789", M),
        ("1.5", M),
        (".5", M),
        ("1.", M),
        ("1e10", M),
        ("1E-10", M),
        ("0x1F", M),
        ("0Xab", M),
        (
            "SELECT 1, 1.5, .5, 1., 1e10, 1E-10, 0x1F, 0Xab",
            f"SELECT {M}, {M}, {M}, {M}, {M}, {M}, {M}, {M}",
        ),
        ("1e+ 1e 0x 0xG", f"{M}e+ {M}e {M}x {M}xG"),
        (
            "col1 @p1 #tmp $var _x [Col 2] abc123",
            "col1 @p1 #tmp $var _x [Col 2] abc123",
        ),
        ("123abc", f"{M}abc"),
        ("$1 +$2 -$3 $-4 $+5 €1,234.56 £1.234,56 ¥42", " ".join([M] * 8)),
        ("€1.234,56", M),
        ("$1..2", f"{M}.{M}"),
        ("$ $x x$1", "$ $x x$1"),
    ],
)
def test_redact_literals_numbers_and_money_boundaries(text, expected):
    assert redact_literals(text) == expected


def test_redact_numbers_false_keeps_numbers_money_and_hex_but_redacts_other_literals():
    text = "1 1.5 0xAB $2 +$3 'a' --c\n"
    assert redact_literals(text, redact_numbers=False) == f"1 1.5 0xAB $2 +$3 {M} {M}\n"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("--line\nnext --eof", f"{M}\nnext {M}"),
        ("--crlf\r\nnext --cr\rnext --lf\nnext", f"{M}\r\nnext {M}\rnext {M}\nnext"),
        ("/* block */ after", f"{M} after"),
        ("/* outer /* inner */ tail */ after", f"{M} after"),
        ("/* open", M),
        ("*/ / * //", "*/ / * //"),
        ("/* string mark */ '-- not comment'", f"{M} {M}"),
        ("'/* not a comment */'", M),
    ],
)
def test_redact_literals_comments_and_boundaries(text, expected):
    assert redact_literals(text) == expected


def test_redact_literals_double_quotes_follow_quoted_identifier_mode():
    text = "SELECT \"Dq\" [Br] 'lit'"
    assert redact_literals(text) == f'SELECT "Dq" [Br] {M}'
    assert redact_literals(text, quoted_identifier=False) == f"SELECT {M} [Br] {M}"
    assert redact_literals('"a""b"', quoted_identifier=False) == M


def test_redact_literals_unclosed_double_quote_switches_to_fallback():
    text = "\"broken [not-ident] 'secret' -- leak"
    assert redact_literals(text) == f"{M}broken [not-ident] {M} {M}"


def test_redact_literals_unclosed_bracket_switches_to_fallback():
    text = "[broken \"literal\" 'secret' -- leak"
    assert redact_literals(text) == f"[broken {M} {M} {M}"


def test_strip_and_quote_identifier_edge_cases():
    assert strip_ident(None) == ""
    assert strip_ident("") == ""
    assert strip_ident("   ") == ""
    assert strip_ident(" [Order Details] ") == "Order Details"
    assert strip_ident("[]") == ""
    assert strip_ident("[a]]b]") == "a]b"
    assert strip_ident("[[a]]]") == "[a]"
    assert strip_ident("[") == "["
    assert strip_ident("]") == "]"
    assert strip_ident("[unbalanced") == "[unbalanced"
    assert strip_ident("plain") == "plain"

    assert quote_ident("") == "[]"
    assert quote_ident("[Order Details]") == "[Order Details]"
    assert quote_ident("a]b") == "[a]]b]"
    assert quote_ident("a]b[c") == "[a]]b[c]"
    assert quote_ident(" [x] ") == "[x]"


def test_format_float_boundaries_and_rounding():
    assert format_float(None) == "-"
    assert format_float(0) == "0.000000"
    assert format_float(-1.234, 2) == "-1.23"
    assert format_float(1.235, 2) == "1.24"
    assert format_float(2.5, 0) == "2"
    assert format_float(3.5, 0) == "4"
    assert format_float(12.0, 1) == "12.0"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_file_bytes", 0),
        ("max_file_bytes", -1),
        ("max_elements", 0),
        ("max_elements", -1),
        ("max_depth", 0),
        ("max_depth", -1),
    ],
)
def test_xml_limits_reject_nonpositive_values(field, value):
    with pytest.raises(ValueError, match=field):
        XmlLimits(**{field: value})


def test_xml_limits_accept_positive_values():
    limits = XmlLimits(max_file_bytes=1, max_elements=1, max_depth=1)
    assert limits == XmlLimits(max_file_bytes=1, max_elements=1, max_depth=1)


def test_file_byte_limit_accepts_exact_boundary_and_rejects_one_over():
    exact = len(MINIMAL_PLAN)
    root, name = load_plan_xml(MINIMAL_PLAN, limits=XmlLimits(max_file_bytes=exact))
    assert local_name(root.tag) == "ShowPlanXML"
    assert name == "<bytes>"

    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(MINIMAL_PLAN, limits=XmlLimits(max_file_bytes=exact - 1))
    assert excinfo.value.code == "plan_too_large"


def test_file_byte_limit_accepts_bytearray_and_checks_before_parsing():
    root, name = load_plan_xml(bytearray(MINIMAL_PLAN))
    assert local_name(root.tag) == "ShowPlanXML"
    assert name == "<bytes>"

    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(b"<" * 40, limits=XmlLimits(max_file_bytes=10))
    assert excinfo.value.code == "plan_too_large"


def test_path_byte_limit_accepts_exact_boundary_and_rejects_one_over(tmp_path):
    plan_path = tmp_path / "synthetic.sqlplan"
    plan_path.write_bytes(MINIMAL_PLAN)
    exact = len(MINIMAL_PLAN)

    root, name = load_plan_xml(plan_path, limits=XmlLimits(max_file_bytes=exact))
    assert local_name(root.tag) == "ShowPlanXML"
    assert name == str(plan_path)

    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(plan_path, limits=XmlLimits(max_file_bytes=exact - 1))
    assert excinfo.value.code == "plan_too_large"


def test_empty_file_path_is_invalid_xml(tmp_path):
    plan_path = tmp_path / "empty.sqlplan"
    plan_path.write_bytes(b"")
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(plan_path)
    assert excinfo.value.code == "invalid_xml"


def test_missing_path_reports_plan_not_found(tmp_path):
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(tmp_path / "missing.sqlplan")
    assert excinfo.value.code == "plan_not_found"


def test_element_limit_accepts_exact_boundary_and_rejects_one_over():
    payload = b"<ShowPlanXML><a/><b/><c/></ShowPlanXML>"  # root + 3 children
    root, _ = load_plan_xml(payload, limits=XmlLimits(max_elements=4))
    assert local_name(root.tag) == "ShowPlanXML"

    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(payload, limits=XmlLimits(max_elements=3))
    assert excinfo.value.code == "plan_too_complex"


def test_depth_limit_accepts_exact_boundary_and_rejects_one_over():
    payload = b"<ShowPlanXML><a><b/></a></ShowPlanXML>"  # depths 1, 2, 3
    root, _ = load_plan_xml(payload, limits=XmlLimits(max_depth=3))
    assert local_name(root.tag) == "ShowPlanXML"

    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(payload, limits=XmlLimits(max_depth=2))
    assert excinfo.value.code == "plan_too_deep"

    root_only, _ = load_plan_xml(MINIMAL_PLAN, limits=XmlLimits(max_depth=1))
    assert local_name(root_only.tag) == "ShowPlanXML"
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(b"<ShowPlanXML><a/></ShowPlanXML>", limits=XmlLimits(max_depth=1))
    assert excinfo.value.code == "plan_too_deep"


def test_namespaced_root_is_accepted_and_wrong_root_is_unsupported():
    assert local_name("{urn:example}ShowPlanXML") == "ShowPlanXML"
    assert local_name("ShowPlanXML") == "ShowPlanXML"

    namespaced = b'<p:ShowPlanXML xmlns:p="urn:synthetic"/>'
    root, _ = load_plan_xml(namespaced)
    assert local_name(root.tag) == "ShowPlanXML"

    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(b'<p:NotAPlan xmlns:p="urn:synthetic"/>')
    assert excinfo.value.code == "unsupported_plan"


def test_forbidden_markup_is_rejected_in_ascii_and_utf16_encodings():
    ascii_payloads = [
        b'<!DOCTYPE ShowPlanXML SYSTEM "synthetic.dtd"><ShowPlanXML/>',
        b"<!dOcTyPe ShowPlanXML><ShowPlanXML/>",
        b'<!ENTITY xxe SYSTEM "file:///synthetic/secret">><ShowPlanXML/>',
        b'<!DOCTYPE ShowPlanXML [<!ENTITY x "synthetic">]><ShowPlanXML/>',
        b'<!DOCTYPE ShowPlanXML [<!ENTITY % p SYSTEM "synthetic.dtd"> %p;]><ShowPlanXML/>',
        b"\xef\xbb\xbf<!DOCTYPE ShowPlanXML><ShowPlanXML/>",
    ]
    for payload in ascii_payloads:
        with pytest.raises(PlanError) as excinfo:
            load_plan_xml(payload)
        assert excinfo.value.code == "unsafe_xml"

    markup = "<!DOCTYPE ShowPlanXML><ShowPlanXML/>"
    utf16_payloads = [
        b"\xff\xfe" + markup.encode("utf-16-le"),
        b"\xfe\xff" + markup.encode("utf-16-be"),
        '<?xml version="1.0" encoding="utf-16"?><!ENTITY xxe SYSTEM "synthetic">'
        "<ShowPlanXML/>".encode("utf-16"),
        '<!ENTITY xxe SYSTEM "file:///synthetic/secret"><ShowPlanXML/>'.encode(
            "utf-16-le"
        ),
        '<!ENTITY xxe SYSTEM "file:///synthetic/secret"><ShowPlanXML/>'.encode(
            "utf-16-be"
        ),
    ]
    for payload in utf16_payloads:
        with pytest.raises(PlanError) as excinfo:
            load_plan_xml(payload)
        assert excinfo.value.code == "unsafe_xml"


def test_entity_reference_without_declaration_is_invalid_xml_not_unsafe():
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(b"<ShowPlanXML>&xxe;</ShowPlanXML>")
    assert excinfo.value.code == "invalid_xml"


@pytest.mark.parametrize(
    "payload",
    [
        b'<?xml version="1.0" encoding="utf-8"?><ShowPlanXML/>',
        b"\xef\xbb\xbf" + b'<?xml version="1.0" encoding="utf-8"?><ShowPlanXML/>',
        '<?xml version="1.0" encoding="utf-16"?><ShowPlanXML/>'.encode("utf-16"),
        b"\xff\xfe"
        + '<?xml version="1.0" encoding="utf-16"?><ShowPlanXML/>'.encode("utf-16-le"),
        b"\xfe\xff"
        + '<?xml version="1.0" encoding="utf-16"?><ShowPlanXML/>'.encode("utf-16-be"),
        '<?xml version="1.0" encoding="utf-16"?><ShowPlanXML/>'.encode("utf-16-le"),
        '<?xml version="1.0" encoding="utf-16"?><ShowPlanXML/>'.encode("utf-16-be"),
        b'<?xml version="1.0" encoding="utf-16"?><ShowPlanXML/>',
        b"\xef\xbb\xbf" + b'<?xml version="1.0" encoding="utf-16"?><ShowPlanXML/>',
        '<?xml version="1.0" encoding="iso-8859-1"?><ShowPlanXML name="caf\xe9"/>'.encode(
            "latin-1"
        ),
    ],
)
def test_supported_and_stale_encoding_declarations_are_accepted(payload):
    root, name = load_plan_xml(payload)
    assert local_name(root.tag) == "ShowPlanXML"
    assert name == "<bytes>"


def test_latin1_declaration_preserves_non_ascii_attribute():
    payload = '<?xml version="1.0" encoding="iso-8859-1"?><ShowPlanXML name="caf\xe9"/>'.encode(
        "latin-1"
    )
    root, _ = load_plan_xml(payload)
    assert root.attrib["name"] == "caf\u00e9"


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"   \t\r\n",
        b"\xef\xbb\xbf",
        b"\xff\xfe",
        b"<ShowPlanXML>",
        b"<ShowPlanXML><a></b></ShowPlanXML>",
        b"<ShowPlanXML/> trailing",
        b"<ShowPlanXML/><ShowPlanXML/>",
        b"<ShowPlanXML attr=unquoted/>",
        b"<ShowPlanXML>\x00</ShowPlanXML>",
        b'<?xml version="1.0" encoding="utf-8"?><ShowPlanXML name="\xff"/>',
        "<ShowPlanXML><a></ShowPlanXML>".encode("utf-16"),
    ],
)
def test_malformed_documents_raise_invalid_xml(payload):
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(payload)
    assert excinfo.value.code == "invalid_xml"


def test_source_name_override_and_detected_names(tmp_path):
    _, bytes_name = load_plan_xml(MINIMAL_PLAN)
    assert bytes_name == "<bytes>"
    _, override = load_plan_xml(MINIMAL_PLAN, source_name="synthetic.sqlplan")
    assert override == "synthetic.sqlplan"

    path = tmp_path / "detected.sqlplan"
    path.write_bytes(MINIMAL_PLAN)
    _, detected = load_plan_xml(path)
    assert detected == str(path)


@pytest.mark.parametrize(
    "payload",
    [
        b'<?xml version="1.0" encoding="x-unknown"?><ShowPlanXML/>',
        b'<?xml version="1.0" encoding="shift_jis"?><ShowPlanXML/>',
    ],
)
@pytest.mark.xfail(
    strict=True,
    reason=(
        "Real bug: load_plan_xml only catches ElementTree.ParseError, so an "
        "unknown or multi-byte XML encoding declaration lets LookupError or "
        "ValueError escape instead of raising PlanError('invalid_xml')."
    ),
)
def test_unsupported_encoding_declaration_raises_plan_error(payload):
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(payload)
    assert excinfo.value.code == "invalid_xml"
