"""End-to-end checks that fake plan secrets stay out of CLI output."""
from __future__ import annotations

import json
import xml.sax.saxutils as sax
from pathlib import Path

import pytest

from sql_optimizer_toolkit import cli, parser

CASES = json.loads((Path(__file__).parent / "redaction_kit" / "cases.json").read_text())
PARAM_CASES = [pytest.param(case, id=case["name"]) for case in CASES]


def _plan(case: dict[str, str]) -> str:
    value = sax.quoteattr(case["value"])[1:-1]
    statement = "SELECT 1 AS kept"
    extra = ""
    surface = case["surface"]
    if surface == "statement":
        statement = "SELECT '" + case["value"] + "' AS kept"
    elif surface == "statement_n":
        statement = "SELECT N'" + case["value"] + "' AS kept"
    elif surface == "statement_quote":
        statement = "SELECT 'before ''" + case["value"] + "'' after' AS kept"
    elif surface == "statement_line_comment":
        statement = "SELECT 1 -- " + case["value"]
    elif surface == "statement_block_comment":
        statement = "SELECT 1 /* " + case["value"] + " */"
    elif surface in {"statement_number", "statement_money"}:
        statement = "SELECT " + case["value"] + " AS kept"
    elif surface == "parameter_compiled":
        extra = f'<ColumnReference Column="@p" ParameterDataType="nvarchar(100)" ParameterCompiledValue="{value}" />'
    elif surface == "parameter_runtime":
        extra = f'<ColumnReference Column="@p" ParameterDataType="nvarchar(100)" ParameterRuntimeValue="{value}" />'
    elif surface == "expression":
        extra = f'<ScalarOperator ScalarString="[t].[c] = \'{value}&#39;" />'
    elif surface == "warning":
        extra = f'<Warnings><PlanAffectingConvert Expression="\'{value}\'" /></Warnings>'
    elif surface == "missing_index":
        extra = f'<MissingIndexes><MissingIndexGroup Impact="99"><MissingIndex Database="db" Schema="dbo" Table="safe"><ColumnGroup Usage="EQUALITY"><Column Name="{value}" /></ColumnGroup></MissingIndex></MissingIndexGroup></MissingIndexes>'
    # Expressions, parameters, and warnings must be under RelOp; missing indexes under QueryPlan.
    rel_body = extra if surface in {"parameter_compiled", "parameter_runtime", "expression", "warning"} else ""
    query_extra = extra if surface == "missing_index" else ""
    return (
        '<ShowPlanXML xmlns="http://schemas.microsoft.com/sqlserver/2004/07/showplan">'
        '<BatchSequence><Batch><Statements><StmtSimple StatementId="1" '
        f'StatementText={sax.quoteattr(statement)} StatementSubTreeCost="1" StatementEstRows="5">'
        f'<QueryPlan>{query_extra}<RelOp NodeId="0" PhysicalOp="Table Scan" LogicalOp="Table Scan" '
        f'EstimateRows="5" EstimatedTotalSubtreeCost="1">{rel_body}</RelOp></QueryPlan>'
        '</StmtSimple></Statements></Batch></BatchSequence></ShowPlanXML>'
    )


def _invoke(monkeypatch, args: list[str], capsys) -> tuple[int, str, str]:
    monkeypatch.setattr("sys.argv", ["sqlopt", *args])
    code = cli.main()
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.mark.parametrize("case", PARAM_CASES)
def test_fake_values_never_reach_cli_channels(case, tmp_path, monkeypatch, capsys):
    if case["kind"] == "refusal":
        source = tmp_path / (case["name"] + ".sqlplan")
        malformed = f'<ShowPlanXML>{case["value"]}</Broken>'
        truncated = f'<ShowPlanXML><BatchSequence><Batch><Statements><StmtSimple StatementText="{case["value"]}'
        source.write_text(malformed if case["surface"] == "malformed" else truncated, encoding="utf-8")
        for command in ("analyze", "compare"):
            for fmt in ("text", "json", "markdown"):
                refusal_output = tmp_path / f"{case['name']}-{command}-{fmt}.out"
                args = [command, str(source)] if command == "analyze" else ["compare", str(source), str(source)]
                code, out, err = _invoke(
                    monkeypatch,
                    [*args, "--format", fmt, "--output", str(refusal_output)],
                    capsys,
                )
                assert code == 1
                assert out == ""
                assert "sqlopt: invalid_xml:" in err
                assert case["value"] not in out + err
                assert not refusal_output.exists()
        return
    source = tmp_path / (case["name"] + ".sqlplan")
    source.write_text(_plan(case), encoding="utf-8")
    for command in ("analyze", "compare"):
        for fmt in ("text", "json", "markdown"):
            output = tmp_path / f"{case['name']}-{command}-{fmt}.out"
            args = [command, str(source)] if command == "analyze" else ["compare", str(source), str(source)]
            code, stdout, stderr = _invoke(
                monkeypatch, [*args, "--format", fmt, "--output", str(output)], capsys
            )
            rendered = output.read_text(encoding="utf-8") if output.exists() else ""
            all_channels = stdout + stderr + rendered
            assert code == 0, (case["name"], command, fmt, stderr)
            assert not stderr
            assert not stdout
            assert rendered.strip(), (case["name"], command, fmt)
            expected = "optimizer" if command == "analyze" else "unchanged"
            assert expected in rendered.lower()
            assert case["value"] not in all_channels
            if fmt == "json":
                payload = json.loads(rendered)
                if command == "analyze":
                    assert payload["plan"]["statement_count"] == 1
                else:
                    assert "verdict" in json.dumps(payload).lower()
            else:
                assert "Statements" in rendered
            stdout_code, stdout_report, stdout_err = _invoke(
                monkeypatch, [*args, "--format", fmt], capsys
            )
            assert stdout_code == 0 and not stdout_err
            assert stdout_report.strip() and case["value"] not in stdout_report

    # JSON is the fullest report: it must carry the value once redaction is off.
    show_code, show_stdout, show_stderr = _invoke(
        monkeypatch, ["analyze", str(source), "--show-literals", "--format", "json"], capsys
    )
    assert show_code == 0 and not show_stderr
    assert case["value"] in show_stdout, (case["name"], show_stdout)


def test_missing_index_column_is_kept_in_analyze_report(tmp_path, monkeypatch, capsys):
    case = {
        "value": "FAKE_index_Kappa_720",
        "surface": "missing_index",
    }
    source = tmp_path / "missing-index.sqlplan"
    source.write_text(_plan(case), encoding="utf-8")
    code, stdout, stderr = _invoke(monkeypatch, ["analyze", str(source)], capsys)
    assert code == 0 and not stderr
    assert case["value"] in stdout


def test_show_literals_is_explicit_opt_out(tmp_path, monkeypatch, capsys):
    case = CASES[0]
    source = tmp_path / "opt-out.sqlplan"
    source.write_text(_plan(case), encoding="utf-8")
    code, stdout, stderr = _invoke(monkeypatch, ["analyze", str(source), "--show-literals"], capsys)
    assert code == 0 and not stderr and case["value"] in stdout


def test_identity_redactor_negative_control(tmp_path, monkeypatch, capsys):
    case = CASES[0]
    source = tmp_path / "negative-control.sqlplan"
    source.write_text(_plan(case), encoding="utf-8")
    calls = []

    def identity(text, **kwargs):
        calls.append(text)
        return text

    monkeypatch.setattr(parser, "redact_literals", identity)
    code, stdout, stderr = _invoke(monkeypatch, ["analyze", str(source)], capsys)
    assert code == 0 and not stderr
    assert calls
    assert case["value"] in stdout
