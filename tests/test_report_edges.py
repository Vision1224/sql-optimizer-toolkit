"""Exact output, ordering, truncation, redaction, and empty-state report tests."""

from __future__ import annotations

import json

import pytest

from sql_optimizer_toolkit.model import (
    AnalysisResult,
    Finding,
    MissingIndex,
    OperatorInfo,
    ParameterInfo,
    ParsedPlan,
    StatementInfo,
    WarningInfo,
)
from sql_optimizer_toolkit.parser import parse_plan
from sql_optimizer_toolkit.report import build_report, render, report_json


def _statement(
    statement_id: int,
    text: str,
    cost: float,
    rows: float,
    *,
    operator_count: int = 2,
) -> StatementInfo:
    return StatementInfo(
        statement_id=statement_id,
        text=text,
        statement_type="SELECT",
        estimated_cost=cost,
        estimated_rows=rows,
        optimization_level="FULL",
        early_abort_reason=None,
        query_hash=None,
        plan_hash=None,
        operator_count=operator_count,
    )


def _operator(
    *,
    statement_id: int,
    node_id: int,
    physical_op: str,
    estimated_rows: float | None,
    estimated_subtree_cost: float | None,
    cost_percent: float | None,
    object_name: str | None = None,
    index_name: str | None = None,
) -> OperatorInfo:
    return OperatorInfo(
        statement_id=statement_id,
        node_id=node_id,
        physical_op=physical_op,
        logical_op=physical_op,
        estimated_rows=estimated_rows,
        estimated_subtree_cost=estimated_subtree_cost,
        estimate_cpu=None,
        estimate_io=None,
        avg_row_size=None,
        parallel=False,
        actual_rows=None,
        actual_executions=None,
        cost_percent=cost_percent,
        object_name=object_name,
        index_name=index_name,
        child_count=1,
    )


def _finding(
    code: str,
    severity: str,
    title: str,
    detail: str,
    *,
    statement_id: int | None = None,
    node_id: int | None = None,
    recommendation: str | None = None,
) -> Finding:
    return Finding(
        code=code,
        severity=severity,
        title=title,
        detail=detail,
        recommendation=recommendation,
        statement_id=statement_id,
        node_id=node_id,
        evidence={"marker": code},
    )


def _analysis(findings: tuple[Finding, ...]) -> AnalysisResult:
    return AnalysisResult(
        findings=findings,
        findings_truncated=False,
        metrics={"statement_count": 2, "operator_count": 4, "scan_count": 1},
    )


def _sample_plan() -> ParsedPlan:
    statements = (
        _statement(2, "  SELECT second\n FROM T2  ", 2.3456789, 2.34567),
        _statement(1, "SELECT first", 1.23456789, 10.0, operator_count=3),
    )
    operators = (
        _operator(
            statement_id=2,
            node_id=2,
            physical_op="Table Scan",
            estimated_rows=20.0,
            estimated_subtree_cost=5.0,
            cost_percent=55.555,
            object_name="dbo.A",
        ),
        _operator(
            statement_id=1,
            node_id=3,
            physical_op="Index Seek",
            estimated_rows=1.23456,
            estimated_subtree_cost=10.0,
            cost_percent=10.0,
            object_name="dbo.B",
            index_name="IX_B",
        ),
        _operator(
            statement_id=1,
            node_id=2,
            physical_op="Compute Scalar",
            estimated_rows=3.0,
            estimated_subtree_cost=5.0,
            cost_percent=20.0,
            object_name="dbo.D",
        ),
        _operator(
            statement_id=1,
            node_id=1,
            physical_op="Sort",
            estimated_rows=2.0,
            estimated_subtree_cost=5.0,
            cost_percent=30.0,
        ),
    )
    missing_indexes = (
        MissingIndex(
            impact=20.0,
            database="db",
            schema="dbo",
            table="T",
            equality_columns=("A",),
            inequality_columns=(),
            include_columns=("B",),
            ddl="CREATE NONCLUSTERED INDEX [IX_T] ON [db].[dbo].[T] ([A]);",
        ),
    )
    warnings = (
        WarningInfo(statement_id=1, node_id=3, kind="Wait", attributes={"WaitType": "[CXPACKET]"}),
    )
    parameters = (
        ParameterInfo(
            statement_id=1,
            name="@p",
            data_type="int",
            compiled_value="[redacted]",
            runtime_value="[redacted]",
        ),
    )
    return ParsedPlan(
        source="synthetic.sqlplan",
        statements=statements,
        operators=operators,
        warnings=warnings,
        missing_indexes=missing_indexes,
        parameters=parameters,
        degree_of_parallelism=4,
        total_estimated_cost=3.75,
        truncated=False,
        literals_redacted=True,
    )


def _sample_findings() -> tuple[Finding, ...]:
    return (
        _finding(
            "z-high",
            "high",
            "High finding",
            "high detail",
            statement_id=1,
            node_id=3,
            recommendation="do high",
        ),
        _finding(
            "a-medium",
            "medium",
            "Medium | finding",
            "medium detail",
        ),
    )


def _report(*, top: int = 10, source: str | None = "override.sqlplan"):
    return build_report(
        _sample_plan(),
        _analysis(_sample_findings()),
        tool_version="9.9.9",
        top=top,
        limits={"max_depth": 10},
        source=source,
    )


def _operator_rows(report):
    return [
        (
            operator["statement_id"],
            operator["node_id"],
            operator["physical_op"],
            operator["estimated_rows"],
            operator["estimated_subtree_cost"],
            operator["cost_percent"],
            operator["object_name"],
        )
        for operator in report["operators"]
    ]


def test_json_has_sorted_keys_exact_order_and_exact_values():
    report = _report()
    text = report_json(report)
    payload = json.loads(text)

    assert list(payload) == sorted(payload)
    assert text.startswith('{\n  "findings": [\n    {\n      "code": "z-high",\n')
    assert text.endswith("\n}\n")
    assert payload["plan"]["source"] == "override.sqlplan"
    assert payload["plan"]["statement_count"] == 2
    assert payload["plan"]["operator_count"] == 4
    assert payload["plan"]["total_estimated_cost"] == 3.75
    assert payload["plan"]["degree_of_parallelism"] == 4
    assert payload["plan"]["metrics"] == {
        "statement_count": 2,
        "operator_count": 4,
        "scan_count": 1,
    }
    assert payload["plan"]["truncated"] is False
    assert payload["plan"]["literals_redacted"] is True
    assert payload["limits"] == {"max_depth": 10}
    assert [statement["statement_id"] for statement in payload["statements"]] == [1, 2]
    assert payload["statements"][0]["estimated_cost"] == 1.234568
    assert payload["statements"][0]["estimated_rows"] == 10.0
    assert payload["statements"][1]["estimated_cost"] == 2.345679
    assert payload["statements"][1]["estimated_rows"] == 2.3457
    assert payload["statements"][1]["text"] == "  SELECT second\n FROM T2  "
    assert _operator_rows(payload) == [
        (1, 3, "Index Seek", 1.2346, 10.0, 10.0, "dbo.B"),
        (1, 1, "Sort", 2.0, 5.0, 30.0, None),
        (1, 2, "Compute Scalar", 3.0, 5.0, 20.0, "dbo.D"),
        (2, 2, "Table Scan", 20.0, 5.0, 55.55, "dbo.A"),
    ]
    assert payload["operators_truncated"] is False
    assert [finding["code"] for finding in payload["findings"]] == ["z-high", "a-medium"]
    assert payload["findings"][0]["evidence"] == {"marker": "z-high"}
    assert payload["findings"][1]["title"] == "Medium | finding"
    assert payload["summary"] == {
        "critical": 0,
        "high": 1,
        "medium": 1,
        "low": 0,
        "info": 0,
        "total": 2,
    }
    assert payload["missing_indexes"][0]["impact"] == 20.0
    assert payload["warnings"] == [
        {"statement_id": 1, "node_id": 3, "kind": "Wait", "attributes": {"WaitType": "[CXPACKET]"}}
    ]
    assert payload["parameters"] == [
        {
            "statement_id": 1,
            "name": "@p",
            "data_type": "int",
            "compiled_value": "[redacted]",
            "runtime_value": "[redacted]",
        }
    ]


def test_text_exact_content_and_ordering():
    lines = render(_report(), "text").splitlines()

    assert lines[0] == "SQL Optimizer Toolkit 9.9.9 - execution plan report"
    assert lines[1] == "=" * 72
    assert lines[2] == "Plan: override.sqlplan"
    assert lines[3] == "Statements: 2   Operators: 4   Estimated cost: 3.750000   Max DOP: 4"
    assert lines[4] == "Findings: 1 high, 1 medium"
    assert lines[5:8] == ["", "Statements", "----------"]
    assert lines[8] == "  [1] SELECT  cost=1.234568  rows=10  opt=FULL  ops=3"
    assert lines[9] == "      SELECT first"
    assert lines[10] == "  [2] SELECT  cost=2.345679  rows=2  opt=FULL  ops=2"
    assert lines[11] == "      SELECT second FROM T2"
    assert lines[12:15] == ["", "Findings", "--------"]
    assert lines[15] == "  [HIGH] z-high - High finding (statement 1, node 3)"
    assert lines[16] == "      high detail"
    assert lines[17] == "      Recommendation: do high"
    assert lines[18] == "  [MEDIUM] a-medium - Medium | finding"
    assert lines[19] == "      medium detail"
    assert lines[20] == ""
    assert lines[21] == "Top 4 operators by estimated subtree cost"
    assert lines[22] == "---------------------------------------------"
    assert lines[23] == (
        "  Node  Stmt  Physical operation        Est. rows     Subtree cost   % stmt  Object"
    )
    assert lines[24] == "     3     1  Index Seek                         1      10.000000   10.00  dbo.B"
    assert lines[25] == "     1     1  Sort                               2       5.000000   30.00  -"
    assert lines[26] == "     2     1  Compute Scalar                     3       5.000000   20.00  dbo.D"
    assert lines[27] == "     2     2  Table Scan                        20       5.000000   55.55  dbo.A"
    assert lines[28] == ""
    assert lines[29] == "Missing index recommendations"
    assert lines[30] == "-----------------------------"
    assert lines[31] == "  [20.00%] db.dbo.T"
    assert lines[32] == "      CREATE NONCLUSTERED INDEX [IX_T] ON [db].[dbo].[T] ([A]);"
    assert lines[33] == ""
    assert lines[34] == "Limits and scope"
    assert lines[35] == "----------------"
    assert lines[36] == '  {"max_depth": 10}'
    assert lines[37] == "  Static estimate analysis only: no SQL was executed and no database was contacted."
    assert len(lines) == 38


def test_markdown_exact_content_and_ordering():
    lines = render(_report(), "markdown").splitlines()

    assert lines[0] == "# SQL Optimizer Toolkit 9.9.9 report"
    assert lines[2] == "| Metric | Value |"
    assert lines[3] == "| --- | --- |"
    assert lines[4] == "| Plan | `override.sqlplan` |"
    assert lines[5] == "| Statements | 2 |"
    assert lines[6] == "| Operators | 4 |"
    assert lines[7] == "| Estimated cost | 3.750000 |"
    assert lines[8] == "| Max DOP | 4 |"
    assert lines[9] == "| Findings | 2 (1 high, 1 medium) |"
    assert lines[11:15] == [
        "## Findings",
        "",
        "| Severity | Code | Statement | Node | Title |",
        "| --- | --- | ---: | ---: | --- |",
    ]
    assert lines[15] == "| HIGH | `z-high` | 1 | 3 | High finding |"
    assert lines[16] == "| MEDIUM | `a-medium` | - | - | Medium \\| finding |"
    assert lines[18] == "### Details and recommendations"
    assert lines[20] == "- **HIGH / z-high**: high detail"
    assert lines[21] == "  - Recommendation: do high"
    assert lines[22] == "- **MEDIUM / a-medium**: medium detail"
    assert lines[24] == "## Top operators"
    assert lines[26] == "| Node | Stmt | Physical operation | Est. rows | Subtree cost | % stmt | Object |"
    assert lines[27] == "| ---: | ---: | --- | ---: | ---: | ---: | --- |"
    assert lines[28] == "| 3 | 1 | Index Seek | 1 | 10.000000 | 10.00 | dbo.B |"
    assert lines[29] == "| 1 | 1 | Sort | 2 | 5.000000 | 30.00 | - |"
    assert lines[30] == "| 2 | 1 | Compute Scalar | 3 | 5.000000 | 20.00 | dbo.D |"
    assert lines[31] == "| 2 | 2 | Table Scan | 20 | 5.000000 | 55.55 | dbo.A |"
    assert lines[33] == "## Missing index recommendations"
    assert lines[35] == "- **20.00%** on `db.dbo.T`"
    assert lines[37] == "```sql"
    assert lines[38] == "CREATE NONCLUSTERED INDEX [IX_T] ON [db].[dbo].[T] ([A]);"
    assert lines[39] == "```"
    assert len(lines) == 46
    assert lines[-4:] == [
        "## Scope",
        "",
        "Static estimate analysis only. No SQL was executed and no database was contacted.",
        'Limits: `{"max_depth": 10}`',
    ]


def test_top_truncation_controls_operator_rows_and_messages_in_every_format():
    report = _report(top=2)
    assert _operator_rows(report) == [
        (1, 3, "Index Seek", 1.2346, 10.0, 10.0, "dbo.B"),
        (1, 1, "Sort", 2.0, 5.0, 30.0, None),
    ]
    assert report["operators_truncated"] is True

    text = render(report, "text")
    assert "Top 2 operators by estimated subtree cost" in text
    assert "  ... operator list truncated by --top" in text
    assert "Compute Scalar" not in text
    assert "Table Scan" not in text

    markdown = render(report, "markdown")
    assert "| 3 | 1 | Index Seek |" in markdown
    assert "| 1 | 1 | Sort |" in markdown
    assert "Compute Scalar" not in markdown
    assert "_Operator list truncated by `--top`._" in markdown


def test_top_exact_count_does_not_set_truncated_or_print_marker():
    report = _report(top=4)
    assert len(report["operators"]) == 4
    assert report["operators_truncated"] is False
    assert "truncated by --top" not in render(report, "text")
    assert "_Operator list truncated by `--top`._" not in render(report, "markdown")


def test_empty_findings_render_exact_no_findings_state():
    report = build_report(
        _sample_plan(),
        _analysis(()),
        tool_version="9.9.9",
        top=10,
        limits={"max_depth": 10},
    )
    text = render(report, "text")
    markdown = render(report, "markdown")
    payload = json.loads(report_json(report))

    assert "Findings: no findings" in text
    assert "  No findings at the configured thresholds." in text
    assert "### Details and recommendations" not in markdown
    assert "| - | - | - | - | No findings at the configured thresholds. |" in markdown
    assert payload["summary"] == {
        "critical": 0,
        "high": 0,
        "medium": 0,
        "low": 0,
        "info": 0,
        "total": 0,
    }
    assert payload["findings"] == []


def test_literals_are_redacted_in_json_text_and_markdown_reports():
    xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<ShowPlanXML xmlns="http://schemas.microsoft.com/sqlserver/2004/07/showplan">'
        b"<BatchSequence><Batch><Statements>"
        b'<StmtSimple StatementId="1" StatementText="SELECT * FROM T WHERE ApiKey = '
        b"'sk_live_secret' AND note = N'secret2' AND n = 12345\" StatementSubTreeCost=\"10\">"
        b'<QueryPlan DegreeOfParallelism="4"><RelOp NodeId="0" PhysicalOp="Compute Scalar" '
        b'LogicalOp="Compute Scalar" EstimateRows="1" EstimatedTotalSubtreeCost="10">'
        b'<ScalarOperator ScalarString="[T].[ApiKey]=\'sk_live_secret\'">'
        b'<ColumnReference Column="[@p]" ParameterDataType="varchar" '
        b'ParameterCompiledValue="sk_live_secret" ParameterRuntimeValue="runtime_secret" />'
        b"</ScalarOperator></RelOp></QueryPlan></StmtSimple>"
        b"</Statements></Batch></BatchSequence></ShowPlanXML>"
    )
    parsed = parse_plan(xml)
    report = build_report(
        parsed,
        _analysis(()),
        tool_version="9.9.9",
        top=10,
        limits={"max_depth": 10},
    )
    json_text = report_json(report)
    text = render(report, "text")
    markdown = render(report, "markdown")

    assert parsed.statements[0].text == (
        "SELECT * FROM T WHERE ApiKey = [redacted] AND note = [redacted] AND n = [redacted]"
    )
    assert parsed.operators[0].expressions == ("[T].[ApiKey]=[redacted]",)
    assert parsed.parameters == (
        ParameterInfo(
            statement_id=1,
            name="[@p]",
            data_type="varchar",
            compiled_value="[redacted]",
            runtime_value="[redacted]",
        ),
    )
    for value in ("sk_live_secret", "secret2", "12345", "runtime_secret"):
        assert value not in json_text
        assert value not in text
        assert value not in markdown
    assert json.loads(json_text)["statements"][0]["text"].endswith("n = [redacted]")
    assert "ApiKey = [redacted]" in text
    assert "[redacted]" in text


def test_build_report_rejects_zero_top_and_render_rejects_unknown_format():
    parsed = _sample_plan()
    analysis = _analysis(())
    with pytest.raises(ValueError):
        build_report(parsed, analysis, tool_version="9.9.9", top=0)
    with pytest.raises(ValueError):
        render(build_report(parsed, analysis, tool_version="9.9.9"), "html")
