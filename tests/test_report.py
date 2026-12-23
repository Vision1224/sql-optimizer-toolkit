from __future__ import annotations

import json

import pytest

from sql_optimizer_toolkit import __version__
from sql_optimizer_toolkit.parser import parse_plan
from sql_optimizer_toolkit.report import build_report, render, report_json
from sql_optimizer_toolkit.rules import analyze


def _report(path, *, top=10):
    parsed = parse_plan(path)
    return build_report(
        parsed,
        analyze(parsed),
        tool_version=__version__,
        top=top,
        limits={"max_file_bytes": 1024},
    )


def test_json_report_schema_and_stability(baseline_path):
    report = _report(baseline_path)
    first = report_json(report)
    second = report_json(_report(baseline_path))
    assert first == second
    payload = json.loads(first)
    assert payload["schema"] == "sqlopt.report/v1"
    assert payload["tool"]["version"] == __version__
    assert payload["plan"]["total_estimated_cost"] == 42.5
    assert payload["summary"]["total"] == len(payload["findings"])
    assert payload["limits"] == {"max_file_bytes": 1024}


def test_text_report_includes_findings_and_ddl(baseline_path):
    text = render(_report(baseline_path), "text")
    assert "[HIGH] missing-index" in text
    assert "CREATE NONCLUSTERED INDEX" in text
    assert "Static estimate analysis only" in text


def test_markdown_report_includes_tables_and_sql(baseline_path):
    markdown = render(_report(baseline_path), "markdown")
    assert "## Findings" in markdown
    assert "| HIGH | `missing-index` |" in markdown
    assert "```sql" in markdown
    assert "## Scope" in markdown


def test_top_n_truncates_operators(baseline_path):
    report = _report(baseline_path, top=2)
    assert len(report["operators"]) == 2
    assert report["operators_truncated"] is True


def test_top_n_exact_does_not_truncate(baseline_path):
    report = _report(baseline_path, top=4)
    assert report["operators_truncated"] is False


def test_render_rejects_unknown_format(baseline_path):
    with pytest.raises(ValueError):
        render(_report(baseline_path), "html")


def test_build_report_rejects_zero_top(baseline_path):
    parsed = parse_plan(baseline_path)
    with pytest.raises(ValueError):
        build_report(parsed, analyze(parsed), tool_version=__version__, top=0)
