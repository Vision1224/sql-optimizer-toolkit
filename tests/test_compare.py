from __future__ import annotations

import json
import re

import pytest

from sql_optimizer_toolkit import __version__
from sql_optimizer_toolkit.cli import main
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


def _without_costs(source, target):
    text = source.read_text(encoding="utf-8")
    target.write_text(
        re.sub(r' (StatementSubTreeCost|EstimatedTotalSubtreeCost)="[^"]*"', "", text),
        encoding="utf-8",
    )
    return target


@pytest.mark.parametrize("uncosted_side", ["baseline", "candidate"])
def test_cli_does_not_compare_a_plan_without_a_cost(
    tmp_path, capsys, baseline_path, uncosted_side
):
    # Before, an uncosted candidate read as "improved -100%" and passed the gate.
    paths = {"baseline": baseline_path, "candidate": baseline_path}
    paths[uncosted_side] = _without_costs(baseline_path, tmp_path / "uncosted.sqlplan")
    code = main(
        ["compare", "--fail-on-regression", str(paths["baseline"]), str(paths["candidate"])]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert f"the {uncosted_side} plan" in captured.err
    assert captured.out == ""


def test_cli_does_not_compare_when_one_statement_has_no_cost(tmp_path, capsys, baseline_path):
    text = baseline_path.read_text(encoding="utf-8")
    start = text.index("<StmtSimple")
    end = text.index("</StmtSimple>") + len("</StmtSimple>")
    uncosted = re.sub(
        r' (StatementSubTreeCost|EstimatedTotalSubtreeCost)="[^"]*"', "", text[start:end]
    )
    mixed = tmp_path / "mixed.sqlplan"
    mixed.write_text(text[:end] + uncosted + text[end:], encoding="utf-8")
    assert main(["compare", str(baseline_path), str(mixed)]) == 1
    assert "the candidate plan" in capsys.readouterr().err


def test_cli_does_not_compare_an_uncompiled_query(tmp_path, capsys, baseline_path):
    text = baseline_path.read_text(encoding="utf-8")
    end = text.index("</StmtSimple>") + len("</StmtSimple>")
    uncompiled = '<StmtSimple StatementType="SELECT" StatementText="SELECT * FROM #t"/>'
    mixed = tmp_path / "mixed.sqlplan"
    mixed.write_text(text[:end] + uncompiled + text[end:], encoding="utf-8")
    assert main(["compare", str(baseline_path), str(mixed)]) == 1
    assert "the candidate plan" in capsys.readouterr().err


@pytest.mark.parametrize("limit", ["--max-statements", "--max-operators"])
def test_cli_does_not_compare_a_cut_off_plan(tmp_path, capsys, baseline_path, limit):
    text = baseline_path.read_text(encoding="utf-8")
    start = text.index("<StmtSimple")
    end = text.index("</StmtSimple>") + len("</StmtSimple>")
    double = tmp_path / "double.sqlplan"
    double.write_text(text[:end] + text[start:end] + text[end:], encoding="utf-8")
    code = main(["compare", limit, "1", str(baseline_path), str(double)])
    assert code == 1
    assert "cut off" in capsys.readouterr().err


@pytest.mark.parametrize("threshold", ["nan", "inf"])
def test_cli_rejects_a_threshold_that_never_fails(baseline_path, candidate_path, threshold):
    with pytest.raises(SystemExit) as stopped:
        main(["compare", "--threshold", threshold, str(candidate_path), str(baseline_path)])
    assert stopped.value.code == 2


@pytest.mark.parametrize(
    "extra",
    [
        '<StmtSimple StatementType="SELECT WITHOUT QUERY" StatementText="SELECT @x"/>',
        '<StmtSimple StatementText="SET NOCOUNT ON"/>',
    ],
)
def test_cli_compares_a_plan_with_statements_that_never_have_a_cost(
    tmp_path, baseline_path, extra
):
    text = baseline_path.read_text(encoding="utf-8")
    end = text.index("</StmtSimple>") + len("</StmtSimple>")
    mixed = tmp_path / "mixed.sqlplan"
    mixed.write_text(text[:end] + extra + text[end:], encoding="utf-8")
    assert main(["compare", "--fail-on-regression", str(mixed), str(mixed)]) == 0


def test_cli_compares_a_lone_plan_costed_on_its_operators_only(tmp_path, baseline_path):
    text = baseline_path.read_text(encoding="utf-8")
    plan = tmp_path / "operators_only.sqlplan"
    plan.write_text(re.sub(r' StatementSubTreeCost="[^"]*"', "", text), encoding="utf-8")
    assert main(["compare", "--fail-on-regression", str(plan), str(plan)]) == 0


def test_cli_does_not_leave_operator_costs_out_of_the_total(tmp_path, capsys, baseline_path):
    text = baseline_path.read_text(encoding="utf-8")
    start = text.index("<StmtSimple")
    end = text.index("</StmtSimple>") + len("</StmtSimple>")
    operators_only = re.sub(r' StatementSubTreeCost="[^"]*"', "", text[start:end])
    mixed = tmp_path / "mixed.sqlplan"
    mixed.write_text(text[:end] + operators_only + text[end:], encoding="utf-8")
    assert main(["compare", str(baseline_path), str(mixed)]) == 1
    assert "the candidate plan" in capsys.readouterr().err
