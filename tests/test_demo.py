from __future__ import annotations

from sql_optimizer_toolkit import __version__
from sql_optimizer_toolkit.demo import build_demo, plan_bytes


def test_demo_manifest_is_self_verifying():
    _, manifest = build_demo(tool_version=__version__, output_format="json")
    assert manifest["schema"] == "sqlopt.demo/v1"
    assert manifest["verified"] is True
    assert manifest["deterministic"] is True
    assert manifest["comparison"]["verdict"] == "improved"
    assert manifest["baseline"]["summary"]["high"] == 6
    assert manifest["candidate"]["summary"]["high"] == 0
    assert len(manifest["report_sha256"]) == 64


def test_demo_is_byte_deterministic():
    first, _ = build_demo(tool_version=__version__, output_format="json")
    second, _ = build_demo(tool_version=__version__, output_format="json")
    assert first == second


def test_demo_markdown_has_portfolio_sections():
    text, _ = build_demo(tool_version=__version__, output_format="markdown")
    assert "# SQL Optimizer Toolkit" in text
    assert "## Baseline plan" in text
    assert "## Candidate plan" in text
    assert "## Comparison" in text
    assert "## Takeaway" in text


def test_demo_text_reports_verification():
    text, _ = build_demo(tool_version=__version__, output_format="text")
    assert "Demo verified: True" in text
    assert "Deterministic: True" in text
    assert "no SQL was executed" in text


def test_bundled_plans_are_present():
    for name in ("orders_baseline.sqlplan", "orders_optimized.sqlplan", "checkout_actual.sqlplan"):
        payload = plan_bytes(name)
        assert payload.startswith(b"<?xml")
        assert b"ShowPlanXML" in payload
