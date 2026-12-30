"""Deterministic report construction and text/JSON/Markdown rendering."""

from __future__ import annotations

import json
from typing import Any

from .model import (
    SCHEMA_ID,
    SEVERITIES,
    SEVERITY_LABEL,
    AnalysisResult,
    ParsedPlan,
)
from .util import format_float, printable_values

_TOOL_NAME = "sql-optimizer-toolkit"


def _round(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


def _operator_canonical(operator) -> dict[str, Any]:
    payload = operator.to_canonical()
    payload["estimated_rows"] = _round(payload["estimated_rows"], 4)
    payload["estimated_subtree_cost"] = _round(payload["estimated_subtree_cost"], 6)
    payload["estimate_cpu"] = _round(payload["estimate_cpu"], 6)
    payload["estimate_io"] = _round(payload["estimate_io"], 6)
    payload["avg_row_size"] = _round(payload["avg_row_size"], 4)
    payload["actual_rows"] = _round(payload["actual_rows"], 4)
    payload["actual_executions"] = _round(payload["actual_executions"], 4)
    payload["cost_percent"] = _round(payload["cost_percent"], 2)
    payload["estimated_rows_read"] = _round(payload["estimated_rows_read"], 4)
    payload["table_cardinality"] = _round(payload["table_cardinality"], 4)
    payload["actual_rows_read"] = _round(payload["actual_rows_read"], 4)
    return payload


def build_report(
    parsed: ParsedPlan,
    analysis: AnalysisResult,
    *,
    tool_version: str,
    top: int = 10,
    limits: dict[str, Any] | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    """Build the stable, JSON-ready report object."""
    if top <= 0:
        raise ValueError("top must be positive")
    operators = sorted(
        parsed.operators,
        key=lambda item: (-(item.estimated_subtree_cost or 0.0), item.statement_id, item.node_id),
    )
    selected_operators = operators[:top]
    statements = []
    for statement in sorted(parsed.statements, key=lambda item: item.statement_id):
        payload = statement.to_canonical()
        payload["estimated_cost"] = _round(payload["estimated_cost"], 6)
        payload["estimated_rows"] = _round(payload["estimated_rows"], 4)
        statements.append(payload)
    missing_indexes = []
    for item in parsed.missing_indexes:
        payload = item.to_canonical()
        payload["impact"] = _round(payload["impact"], 2)
        missing_indexes.append(payload)
    severity_counts = {name: 0 for name in SEVERITIES}
    for finding in analysis.findings:
        severity_counts[finding.severity] += 1
    report = {
        "schema": SCHEMA_ID,
        "tool": {"name": _TOOL_NAME, "version": tool_version},
        "plan": {
            "source": source or parsed.source,
            "statement_count": len(parsed.statements),
            "operator_count": len(parsed.operators),
            "total_estimated_cost": _round(parsed.total_estimated_cost, 6),
            "degree_of_parallelism": parsed.degree_of_parallelism,
            "metrics": dict(analysis.metrics),
            "truncated": parsed.truncated,
            "literals_redacted": parsed.literals_redacted,
        },
        "statements": statements,
        "operators": [_operator_canonical(item) for item in selected_operators],
        "operators_truncated": len(parsed.operators) > len(selected_operators),
        "findings": [item.to_canonical() for item in analysis.findings],
        "findings_truncated": analysis.findings_truncated,
        "summary": {
            **severity_counts,
            "total": len(analysis.findings),
        },
        "missing_indexes": missing_indexes,
        "warnings": [item.to_canonical() for item in parsed.warnings],
        "parameters": [item.to_canonical() for item in parsed.parameters],
        "limits": dict(limits or {}),
    }
    return report


def report_json(report: dict[str, Any]) -> str:
    return json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def _summary_line(report: dict[str, Any]) -> str:
    summary = report["summary"]
    parts = [f"{summary[name]} {name}" for name in SEVERITIES if summary.get(name)]
    return ", ".join(parts) if parts else "no findings"


def render_text(report: dict[str, Any]) -> str:
    plan = report["plan"]
    lines = [
        f"SQL Optimizer Toolkit {report['tool']['version']} - execution plan report",
        "=" * 72,
        f"Plan: {plan['source']}",
        (
            f"Statements: {plan['statement_count']}   Operators: {plan['operator_count']}   "
            f"Estimated cost: {format_float(plan['total_estimated_cost'], 6)}   "
            f"Max DOP: {plan['degree_of_parallelism'] if plan['degree_of_parallelism'] is not None else '-'}"
        ),
        f"Findings: {_summary_line(report)}",
        "",
        "Statements",
        "----------",
    ]
    for statement in report["statements"]:
        lines.append(
            f"  [{statement['statement_id']}] {statement['statement_type'] or 'UNKNOWN'}  "
            f"cost={format_float(statement['estimated_cost'], 6)}  "
            f"rows={format_float(statement['estimated_rows'], 0)}  "
            f"opt={statement['optimization_level'] or '-'}  ops={statement['operator_count']}"
        )
        text = " ".join(statement["text"].split())
        if text:
            lines.append(f"      {text[:200]}")
    lines.extend(["", "Findings", "--------"])
    if not report["findings"]:
        lines.append("  No findings at the configured thresholds.")
    for finding in report["findings"]:
        location = []
        if finding["statement_id"] is not None:
            location.append(f"statement {finding['statement_id']}")
        if finding["node_id"] is not None:
            location.append(f"node {finding['node_id']}")
        suffix = f" ({', '.join(location)})" if location else ""
        lines.append(f"  [{SEVERITY_LABEL[finding['severity']]}] {finding['code']} - {finding['title']}{suffix}")
        lines.append(f"      {finding['detail']}")
        if finding.get("recommendation"):
            lines.append(f"      Recommendation: {finding['recommendation']}")
    lines.extend(["", f"Top {len(report['operators'])} operators by estimated subtree cost", "---------------------------------------------"])
    lines.append("  Node  Stmt  Physical operation        Est. rows     Subtree cost   % stmt  Object")
    for operator in report["operators"]:
        lines.append(
            f"  {operator['node_id']:>4}  {operator['statement_id']:>4}  "
            f"{operator['physical_op'][:24]:<24}  "
            f"{format_float(operator['estimated_rows'], 0):>10}  "
            f"{format_float(operator['estimated_subtree_cost'], 6):>13}  "
            f"{format_float(operator['cost_percent'], 2):>6}  "
            f"{operator['object_name'] or '-'}"
        )
    if report.get("operators_truncated"):
        lines.append("  ... operator list truncated by --top")
    if report["missing_indexes"]:
        lines.extend(["", "Missing index recommendations", "-----------------------------"])
        for item in report["missing_indexes"]:
            table = ".".join(part for part in (item["database"], item["schema"], item["table"]) if part)
            lines.append(f"  [{format_float(item['impact'], 2)}%] {table or 'unknown table'}")
            if item["ddl"]:
                lines.append(f"      {item['ddl']}")
    lines.extend(
        [
            "",
            "Limits and scope",
            "----------------",
            f"  {json.dumps(report.get('limits', {}), sort_keys=True)}",
            "  Static estimate analysis only: no SQL was executed and no database was contacted.",
        ]
    )
    if report.get("findings_truncated"):
        lines.append("  Findings were truncated by --max-findings.")
    return "\n".join(lines) + "\n"


def _md_cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(report: dict[str, Any]) -> str:
    plan = report["plan"]
    summary = report["summary"]
    lines = [
        f"# SQL Optimizer Toolkit {report['tool']['version']} report",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Plan | `{_md_cell(plan['source'])}` |",
        f"| Statements | {plan['statement_count']} |",
        f"| Operators | {plan['operator_count']} |",
        f"| Estimated cost | {format_float(plan['total_estimated_cost'], 6)} |",
        f"| Max DOP | {plan['degree_of_parallelism'] if plan['degree_of_parallelism'] is not None else '-'} |",
        f"| Findings | {summary['total']} ({_summary_line(report)}) |",
        "",
        "## Findings",
        "",
        "| Severity | Code | Statement | Node | Title |",
        "| --- | --- | ---: | ---: | --- |",
    ]
    if not report["findings"]:
        lines.append("| - | - | - | - | No findings at the configured thresholds. |")
    for finding in report["findings"]:
        lines.append(
            f"| {SEVERITY_LABEL[finding['severity']]} | `{finding['code']}` | "
            f"{finding['statement_id'] if finding['statement_id'] is not None else '-'} | "
            f"{finding['node_id'] if finding['node_id'] is not None else '-'} | "
            f"{_md_cell(finding['title'])} |"
        )
    if report["findings"]:
        lines.extend(["", "### Details and recommendations", ""])
        for finding in report["findings"]:
            lines.append(f"- **{SEVERITY_LABEL[finding['severity']]} / {finding['code']}**: {finding['detail']}")
            if finding.get("recommendation"):
                lines.append(f"  - Recommendation: {finding['recommendation']}")
    lines.extend(
        [
            "",
            "## Top operators",
            "",
            "| Node | Stmt | Physical operation | Est. rows | Subtree cost | % stmt | Object |",
            "| ---: | ---: | --- | ---: | ---: | ---: | --- |",
        ]
    )
    for operator in report["operators"]:
        lines.append(
            f"| {operator['node_id']} | {operator['statement_id']} | {_md_cell(operator['physical_op'])} | "
            f"{format_float(operator['estimated_rows'], 0)} | "
            f"{format_float(operator['estimated_subtree_cost'], 6)} | "
            f"{format_float(operator['cost_percent'], 2)} | {_md_cell(operator['object_name'] or '-')} |"
        )
    if report.get("operators_truncated"):
        lines.append("")
        lines.append("_Operator list truncated by `--top`._")
    if report["missing_indexes"]:
        lines.extend(["", "## Missing index recommendations", ""])
        for item in report["missing_indexes"]:
            table = ".".join(part for part in (item["database"], item["schema"], item["table"]) if part)
            lines.append(f"- **{format_float(item['impact'], 2)}%** on `{table or 'unknown table'}`")
            if item["ddl"]:
                lines.extend(["", "```sql", item["ddl"], "```", ""])
    lines.extend(
        [
            "",
            "## Scope",
            "",
            "Static estimate analysis only. No SQL was executed and no database was contacted.",
            f"Limits: `{json.dumps(report.get('limits', {}), sort_keys=True)}`",
        ]
    )
    return "\n".join(lines) + "\n"


def render(report: dict[str, Any], output_format: str) -> str:
    if output_format == "json":
        return report_json(report)
    if output_format == "markdown":
        return render_markdown(printable_values(report))
    if output_format == "text":
        return render_text(printable_values(report))
    raise ValueError(f"unsupported output format: {output_format!r}")
