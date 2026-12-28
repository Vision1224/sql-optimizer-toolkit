from __future__ import annotations

import json

import pytest

from sql_optimizer_toolkit import __version__
from sql_optimizer_toolkit.compare import (
    compare_reports,
    render_comparison,
)
from sql_optimizer_toolkit.parser import parse_plan
from sql_optimizer_toolkit.report import build_report
from sql_optimizer_toolkit.rules import analyze


def _report(path):
    parsed = parse_plan(path)
    return build_report(parsed, analyze(parsed), tool_version=__version__, top=10)


def test_improved_plan(baseline_path, candidate_path):
    comparison = compare_reports(_report(baseline_path), _report(candidate_path))
    assert comparison.verdict == "improved"
    assert comparison.delta_pct == pytest.approx(-92.47)
    high = next(change for change in comparison.changes if change["metric"] == "high")
    assert high["baseline"] == 6
    assert high["candidate"] == 0
    assert high["direction"] == "down"


def test_regressed_plan(baseline_path, candidate_path):
    comparison = compare_reports(_report(candidate_path), _report(baseline_path))
    assert comparison.verdict == "regressed"
    assert comparison.delta_pct > 0


def test_identical_plan_is_unchanged(baseline_path):
    comparison = compare_reports(_report(baseline_path), _report(baseline_path))
    assert comparison.verdict == "unchanged"
    assert comparison.delta_pct == 0


def test_threshold_controls_verdict(baseline_path, candidate_path):
    comparison = compare_reports(_report(baseline_path), _report(candidate_path), threshold_pct=95.0)
    assert comparison.verdict == "unchanged"


def test_negative_threshold_is_rejected(baseline_path):
    with pytest.raises(ValueError):
        compare_reports(_report(baseline_path), _report(baseline_path), threshold_pct=-1)


def test_json_and_markdown_rendering(baseline_path, candidate_path):
    comparison = compare_reports(_report(baseline_path), _report(candidate_path))
    payload = json.loads(render_comparison(comparison, "json"))
    assert payload["schema"] == "sqlopt.comparison/v1"
    assert payload["verdict"] == "improved"
    markdown = render_comparison(comparison, "markdown")
    assert "# Plan comparison: IMPROVED" in markdown
    assert "| Cost |" in markdown


def test_unknown_format_is_rejected(baseline_path):
    comparison = compare_reports(_report(baseline_path), _report(baseline_path))
    with pytest.raises(ValueError):
        render_comparison(comparison, "html")
