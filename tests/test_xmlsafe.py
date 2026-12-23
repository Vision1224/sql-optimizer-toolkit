from __future__ import annotations

import pytest

from sql_optimizer_toolkit.xmlsafe import (
    PlanError,
    XmlLimits,
    load_plan_xml,
    local_name,
)


def test_loads_demo_plan(baseline_path):
    root, name = load_plan_xml(baseline_path)
    assert local_name(root.tag) == "ShowPlanXML"
    assert name == str(baseline_path)


@pytest.mark.parametrize(
    "payload",
    [
        b'<!DOCTYPE ShowPlanXML SYSTEM "http://example.com/plan.dtd"><ShowPlanXML/>',
        b'<!ENTITY xxe SYSTEM "file:///etc/passwd"><ShowPlanXML>&xxe;</ShowPlanXML>',
    ],
)
def test_rejects_dtd_and_entities(payload):
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(payload)
    assert excinfo.value.code == "unsafe_xml"


def test_rejects_invalid_xml():
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(b"<ShowPlanXML><unclosed>")
    assert excinfo.value.code == "invalid_xml"


def test_rejects_wrong_root():
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(b"<NotAPlan/>")
    assert excinfo.value.code == "unsupported_plan"


def test_rejects_empty_document():
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(b"   ")
    assert excinfo.value.code == "invalid_xml"


def test_rejects_oversized_bytes():
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(b"<ShowPlanXML/>" + b" " * 32, limits=XmlLimits(max_file_bytes=16))
    assert excinfo.value.code == "plan_too_large"


def test_rejects_too_many_elements():
    payload = b"<ShowPlanXML><a/><b/><c/></ShowPlanXML>"
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(payload, limits=XmlLimits(max_elements=2))
    assert excinfo.value.code == "plan_too_complex"


def test_rejects_excessive_depth():
    payload = b"<ShowPlanXML><a><b><c/></b></a></ShowPlanXML>"
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(payload, limits=XmlLimits(max_depth=2))
    assert excinfo.value.code == "plan_too_deep"


def test_missing_file_reports_operational_error(tmp_path):
    with pytest.raises(PlanError) as excinfo:
        load_plan_xml(tmp_path / "missing.sqlplan")
    assert excinfo.value.code == "plan_not_found"


def test_source_name_override(baseline_path):
    _, name = load_plan_xml(baseline_path, source_name="portfolio.sqlplan")
    assert name == "portfolio.sqlplan"


def test_accepts_utf16_showplan():
    payload = (
        '<?xml version="1.0" encoding="utf-16"?>'
        '<ShowPlanXML xmlns="http://schemas.microsoft.com/sqlserver/2004/07/showplan">'
        "<BatchSequence/></ShowPlanXML>"
    ).encode("utf-16")
    root, _ = load_plan_xml(payload)
    assert local_name(root.tag) == "ShowPlanXML"


def test_rejects_utf16_dtd_and_entity():
    for encoding in ("utf-16-le", "utf-16-be"):
        for markup in ("<!DOCTYPE ShowPlanXML>", "<!ENTITY xxe SYSTEM 'file:///etc/passwd'>"):
            payload = f'<?xml version="1.0" encoding="utf-16"?>{markup}<ShowPlanXML/>'.encode(encoding)
            with pytest.raises(PlanError) as excinfo:
                load_plan_xml(payload)
            assert excinfo.value.code == "unsafe_xml"
