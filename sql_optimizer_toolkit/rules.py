"""Deterministic analysis rules for parsed ShowPlan facts."""

from __future__ import annotations

from dataclasses import dataclass

from .model import (
    KEY_LOOKUP_OPERATORS,
    SCAN_OPERATORS,
    SEVERITY_RANK,
    SPILL_WARNINGS,
    AnalysisResult,
    Finding,
    OperatorInfo,
    ParsedPlan,
    WarningInfo,
)
from .util import format_float, truncate

_EVIDENCE_CHARS = 300


@dataclass(frozen=True, slots=True)
class RuleConfig:
    large_scan_rows: float = 10_000.0
    key_lookup_rows: float = 1_000.0
    cardinality_factor: float = 10.0
    cardinality_min_actual: float = 100.0
    missing_index_high_impact: float = 10.0
    missing_index_medium_impact: float = 1.0
    hotspot_percent: float = 30.0
    max_findings: int = 200

    def __post_init__(self) -> None:
        for name in ("large_scan_rows", "key_lookup_rows", "cardinality_factor",
                     "cardinality_min_actual", "hotspot_percent"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        for name in ("missing_index_high_impact", "missing_index_medium_impact"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be zero or positive")
        if self.max_findings <= 0:
            raise ValueError("max_findings must be positive")


def _attributes(warning: WarningInfo) -> str:
    return ", ".join(f"{key}={value}" for key, value in sorted(warning.attributes.items()))


def _spill_findings(warnings: tuple[WarningInfo, ...]) -> list[Finding]:
    grouped: dict[tuple[int, int | None], list[WarningInfo]] = {}
    for warning in warnings:
        if warning.kind in SPILL_WARNINGS:
            grouped.setdefault((warning.statement_id, warning.node_id), []).append(warning)
    findings: list[Finding] = []
    for (statement_id, node_id), items in grouped.items():
        kinds = sorted({item.kind for item in items})
        details = "; ".join(
            f"{item.kind}({_attributes(item)})" if item.attributes else item.kind for item in items
        )
        findings.append(Finding(
            code="tempdb-spill", severity="high", title="Operator spills to tempdb",
            detail=f"{', '.join(kinds)} reported: {details}",
            recommendation=("Reduce the row size or row count entering the operator, update statistics, "
                            "and review memory-grant feedback."),
            statement_id=statement_id, node_id=node_id,
            evidence={"kinds": kinds, "warnings": [item.to_canonical() for item in items]},
        ))
    return findings


def _warning_findings(warnings: tuple[WarningInfo, ...]) -> list[Finding]:
    findings: list[Finding] = []
    seen: set[tuple[str, int, int | None]] = set()
    for warning in warnings:
        key = (warning.kind, warning.statement_id, warning.node_id)
        if key in seen:
            continue
        seen.add(key)
        attributes = _attributes(warning)
        evidence = {"warning": warning.to_canonical()}
        if warning.kind == "NoJoinPredicate":
            findings.append(Finding(
                code="no-join-predicate", severity="critical", title="Join has no predicate",
                detail="The plan contains a NoJoinPredicate warning, which usually means a cross join.",
                recommendation="Add an explicit join predicate and re-check the query logic.",
                statement_id=warning.statement_id, node_id=warning.node_id, evidence=evidence,
            ))
        elif warning.kind == "PlanAffectingConvert":
            expression = truncate(warning.attributes.get("Expression", ""), _EVIDENCE_CHARS)
            issue = warning.attributes.get("ConvertIssue", "unknown issue")
            findings.append(Finding(
                code="implicit-conversion", severity="high",
                title="Implicit conversion can block index seeks",
                detail=f"{issue}. Expression: {expression or 'not provided'}",
                recommendation=("Align parameter and column data types, or change the predicate so the "
                                "column side is not converted."),
                statement_id=warning.statement_id, node_id=warning.node_id,
                evidence={"convert_issue": issue, "expression": expression},
            ))
        elif warning.kind == "MemoryGrantWarning":
            findings.append(Finding(
                code="memory-grant-warning", severity="high", title="Memory grant warning",
                detail=f"MemoryGrantWarning: {attributes or 'no attributes'}",
                recommendation="Review the memory grant, row-size estimates, and concurrency.",
                statement_id=warning.statement_id, node_id=warning.node_id, evidence=evidence,
            ))
        elif warning.kind == "UnmatchedIndexes":
            findings.append(Finding(
                code="unmatched-index", severity="medium", title="Filtered index may not be usable",
                detail=f"UnmatchedIndexes: {attributes or 'no attributes'}",
                recommendation="Check whether the filtered index predicate matches the query predicate.",
                statement_id=warning.statement_id, node_id=warning.node_id, evidence=evidence,
            ))
        elif warning.kind == "Wait":
            findings.append(Finding(
                code="plan-wait", severity="low", title="Plan-level wait reported",
                detail=f"Wait: {attributes or 'no attributes'}",
                recommendation="Correlate the wait type with server-level wait statistics.",
                statement_id=warning.statement_id, node_id=warning.node_id, evidence=evidence,
            ))
        elif warning.kind not in SPILL_WARNINGS:
            findings.append(Finding(
                code="plan-warning", severity="low", title=f"Plan warning: {warning.kind}",
                detail=attributes or "No attributes reported.",
                recommendation="Review the warning in SQL Server Management Studio.",
                statement_id=warning.statement_id, node_id=warning.node_id, evidence=evidence,
            ))
    return findings


def _rows_read(operator: OperatorInfo) -> float | None:
    """Rows the scan reads: ActualRowsRead, else EstimatedRowsRead/TableCardinality/EstimateRows.

    A pushed-down predicate can leave ``EstimateRows`` small while the scan still
    reads the whole table, so rows read is the honest signal for scan size.
    """
    if operator.actual_rows_read is not None:
        return operator.actual_rows_read
    for value in (operator.estimated_rows_read, operator.table_cardinality,
                  operator.estimated_rows):
        if value is not None:
            return value
    return None


def _operator_findings(parsed: ParsedPlan, config: RuleConfig) -> list[Finding]:
    findings: list[Finding] = []
    conversion_nodes = {
        (warning.statement_id, warning.node_id)
        for warning in parsed.warnings if warning.kind == "PlanAffectingConvert"
    }
    for operator in parsed.operators:
        label = operator.object_name or operator.index_name or operator.physical_op
        rows_read = _rows_read(operator)
        if (
            operator.physical_op in SCAN_OPERATORS
            and not operator.is_lookup
            and rows_read is not None
            and rows_read >= config.large_scan_rows
        ):
            findings.append(Finding(
                    code="table-scan-large", severity="high", title=f"Large scan on {label}",
                    detail=(f"{operator.physical_op} reads {format_float(rows_read, 0)} rows "
                            f"(output estimate {format_float(operator.estimated_rows, 0)}) "
                            f"and consumes {format_float(operator.cost_percent, 2)}% "
                            "of statement cost."),
                    recommendation=("Check for a missing or unused predicate/index; verify statistics "
                                    "and consider a covering index."),
                    statement_id=operator.statement_id, node_id=operator.node_id,
                    evidence={"physical_op": operator.physical_op,
                              "rows_read": rows_read,
                              "estimated_rows": operator.estimated_rows,
                              "estimated_rows_read": operator.estimated_rows_read,
                              "table_cardinality": operator.table_cardinality,
                              "actual_rows_read": operator.actual_rows_read,
                              "object": operator.object_name, "index": operator.index_name,
                              "cost_percent": operator.cost_percent},
                ))
        is_lookup = operator.is_lookup or operator.physical_op in KEY_LOOKUP_OPERATORS
        if is_lookup:
            observed = max(operator.estimated_rows or 0.0, operator.actual_rows or 0.0)
            if observed >= config.key_lookup_rows:
                findings.append(Finding(
                    code="key-lookup-hot", severity="medium", title=f"Hot key lookup on {label}",
                    detail=(f"{operator.physical_op} observed {format_float(observed, 0)} rows; "
                            "each lookup adds random I/O."),
                    recommendation="Add the looked-up columns to the seeking index as included columns.",
                    statement_id=operator.statement_id, node_id=operator.node_id,
                    evidence={"physical_op": operator.physical_op,
                              "estimated_rows": operator.estimated_rows,
                              "actual_rows": operator.actual_rows,
                              "actual_executions": operator.actual_executions,
                              "is_lookup": operator.is_lookup,
                              "object": operator.object_name, "index": operator.index_name},
                ))
        if (operator.child_count == 0 and operator.actual_rows is not None
                and operator.estimated_rows is not None and operator.estimated_rows > 0):
            executions = operator.actual_executions or 0.0
            # A parallel operator with one execution per thread ran once; its
            # EstimateRows is the total across threads, so do not divide by DOP.
            if operator.max_executions is not None and operator.max_executions <= 1.0:
                divisor = 1.0
            else:
                divisor = executions if executions > 0 else 1.0
            actual_per_execution = operator.actual_rows / divisor
            if actual_per_execution >= config.cardinality_min_actual:
                ratio = max(actual_per_execution / operator.estimated_rows,
                            operator.estimated_rows / actual_per_execution)
                if ratio >= config.cardinality_factor:
                    findings.append(Finding(
                        code="cardinality-mismatch", severity="medium",
                        title=f"Cardinality estimate off by {ratio:.1f}x",
                        detail=(f"{operator.physical_op} estimated "
                                f"{format_float(operator.estimated_rows, 0)} rows per execution but "
                                f"observed {format_float(actual_per_execution, 0)} per execution "
                                f"({format_float(operator.actual_rows, 0)} over "
                                f"{format_float(executions, 0)} executions)."),
                        recommendation=("Update statistics, check for parameter-sensitive predicates, and "
                                        "validate with representative parameter values."),
                        statement_id=operator.statement_id, node_id=operator.node_id,
                        evidence={"physical_op": operator.physical_op,
                                  "estimated_rows": operator.estimated_rows,
                                  "actual_rows": operator.actual_rows,
                                  "actual_executions": operator.actual_executions,
                                  "actual_rows_per_execution": round(actual_per_execution, 4),
                                  "ratio": round(ratio, 2)},
                    ))
        if operator.physical_op == "User Defined Function" or operator.udf_functions:
            functions = ", ".join(operator.udf_functions) or operator.physical_op
            findings.append(Finding(
                code="scalar-udf", severity="medium", title="Scalar user-defined function in plan",
                detail=f"{functions} runs row by row inside the plan, which can dominate CPU.",
                recommendation="Inline the function or rewrite the predicate as a set-based expression.",
                statement_id=operator.statement_id, node_id=operator.node_id,
                evidence={"physical_op": operator.physical_op,
                          "functions": list(operator.udf_functions)},
            ))
        if (operator.statement_id, operator.node_id) not in conversion_nodes:
            expression = next((value for value in operator.expressions
                               if "CONVERT_IMPLICIT" in value.upper()), None)
            if expression:
                findings.append(Finding(
                    code="implicit-conversion", severity="high",
                    title="Implicit conversion in predicate",
                    detail=f"Expression: {truncate(expression, _EVIDENCE_CHARS)}",
                    recommendation="Align data types so the column side of the predicate is not converted.",
                    statement_id=operator.statement_id, node_id=operator.node_id,
                    evidence={"expression": truncate(expression, _EVIDENCE_CHARS)},
                ))
    return findings


def _statement_findings(parsed: ParsedPlan) -> list[Finding]:
    findings: list[Finding] = []
    parameters_by_statement: dict[int, list[str]] = {}
    for parameter in parsed.parameters:
        parameters_by_statement.setdefault(parameter.statement_id, []).append(
            f"{parameter.name} {parameter.data_type or ''}".strip()
        )
    for statement in parsed.statements:
        reason = statement.early_abort_reason
        if reason == "TimeOut":
            findings.append(Finding(
                code="optimizer-timeout", severity="medium", title="Optimizer stopped on timeout",
                detail="StatementOptmEarlyAbortReason=TimeOut; the chosen plan may be suboptimal.",
                recommendation="Simplify the query, update statistics, or raise the optimization time budget.",
                statement_id=statement.statement_id, evidence={"early_abort_reason": reason},
            ))
        elif reason == "GoodEnoughPlanFound":
            findings.append(Finding(
                code="optimizer-early-abort", severity="info", title="Optimizer stopped early",
                detail="StatementOptmEarlyAbortReason=GoodEnoughPlanFound.",
                statement_id=statement.statement_id, evidence={"early_abort_reason": reason},
            ))
        elif reason:
            findings.append(Finding(
                code="optimizer-early-abort", severity="low",
                title="Optimizer early-abort reason reported",
                detail=f"StatementOptmEarlyAbortReason={reason}.",
                statement_id=statement.statement_id, evidence={"early_abort_reason": reason},
            ))
        parameter_names = parameters_by_statement.get(statement.statement_id, [])
        if parameter_names:
            findings.append(Finding(
                code="parameterized-plan", severity="info",
                title="Plan compiled with parameter values",
                detail="Compiled values: " + truncate(", ".join(sorted(parameter_names)), _EVIDENCE_CHARS),
                recommendation=("Validate the plan with representative parameter values and compare plans "
                                "for skewed values before changing the query."),
                statement_id=statement.statement_id,
                evidence={"parameters": sorted(parameter_names)},
            ))
    return findings


def _hotspot_findings(parsed: ParsedPlan, config: RuleConfig) -> list[Finding]:
    findings: list[Finding] = []
    by_statement: dict[int, list[OperatorInfo]] = {}
    for operator in parsed.operators:
        by_statement.setdefault(operator.statement_id, []).append(operator)
    for statement_id, operators in by_statement.items():
        candidates = [item for item in operators if item.cost_percent is not None]
        if not candidates:
            continue
        top = max(candidates, key=lambda item: (item.cost_percent or 0.0, -(item.node_id)))
        if (top.cost_percent or 0.0) >= config.hotspot_percent:
            findings.append(Finding(
                code="cost-hotspot", severity="info",
                title=f"{top.physical_op} is the cost hotspot",
                detail=(f"Node {top.node_id} accounts for {format_float(top.cost_percent, 2)}% of "
                        f"statement {statement_id} estimated cost."),
                recommendation="Inspect this operator first when tuning the statement.",
                statement_id=statement_id, node_id=top.node_id,
                evidence={"physical_op": top.physical_op, "cost_percent": top.cost_percent,
                          "estimated_subtree_cost": top.estimated_subtree_cost},
            ))
    return findings


def _missing_index_findings(parsed: ParsedPlan, config: RuleConfig) -> list[Finding]:
    findings: list[Finding] = []
    for item in parsed.missing_indexes:
        if item.impact >= config.missing_index_high_impact:
            severity = "high"
        elif item.impact >= config.missing_index_medium_impact:
            severity = "medium"
        else:
            severity = "low"
        table = ".".join(part for part in (item.database, item.schema, item.table) if part)
        columns = ", ".join((*item.equality_columns, *item.inequality_columns))
        findings.append(Finding(
            code="missing-index", severity=severity,
            title=f"Missing index on {table or 'unknown table'}",
            detail=(f"Impact {format_float(item.impact, 2)}%; key columns: {columns or 'none'}; "
                    f"included columns: {', '.join(item.include_columns) or 'none'}."),
            recommendation=item.ddl or None,
            evidence={"impact": item.impact, "database": item.database, "schema": item.schema,
                      "table": item.table,
                      "equality_columns": list(item.equality_columns),
                      "inequality_columns": list(item.inequality_columns),
                      "include_columns": list(item.include_columns)},
        ))
    return findings


def analyze(parsed: ParsedPlan, config: RuleConfig | None = None) -> AnalysisResult:
    """Run every rule and return a deduplicated, severity-sorted finding set."""
    active = config or RuleConfig()
    candidates: list[Finding] = []
    candidates.extend(_missing_index_findings(parsed, active))
    candidates.extend(_spill_findings(parsed.warnings))
    candidates.extend(_warning_findings(parsed.warnings))
    candidates.extend(_operator_findings(parsed, active))
    candidates.extend(_statement_findings(parsed))
    candidates.extend(_hotspot_findings(parsed, active))

    unique: dict[tuple[object, ...], Finding] = {}
    for finding in candidates:
        key = (finding.code, finding.statement_id, finding.node_id, finding.title)
        existing = unique.get(key)
        if existing is None or SEVERITY_RANK[finding.severity] < SEVERITY_RANK[existing.severity]:
            unique[key] = finding
    ordered = sorted(unique.values(), key=lambda item: item.sort_key())
    truncated = len(ordered) > active.max_findings
    retained = ordered[: active.max_findings]

    spill_nodes = {(warning.statement_id, warning.node_id) for warning in parsed.warnings
                   if warning.kind in SPILL_WARNINGS}
    conversion_nodes = {(warning.statement_id, warning.node_id) for warning in parsed.warnings
                        if warning.kind == "PlanAffectingConvert"}
    conversion_nodes.update((operator.statement_id, operator.node_id) for operator in parsed.operators
                            if any("CONVERT_IMPLICIT" in value.upper() for value in operator.expressions))
    metrics = {
        "statement_count": len(parsed.statements),
        "operator_count": len(parsed.operators),
        "scan_count": sum(
            1 for item in parsed.operators
            if item.physical_op in SCAN_OPERATORS and not item.is_lookup
        ),
        "key_lookup_count": sum(
            1 for item in parsed.operators
            if item.is_lookup or item.physical_op in KEY_LOOKUP_OPERATORS
        ),
        "spill_count": len(spill_nodes),
        "implicit_conversion_count": len(conversion_nodes),
        "missing_index_count": len(parsed.missing_indexes),
        "parameter_count": len(parsed.parameters),
    }
    return AnalysisResult(findings=tuple(retained), findings_truncated=truncated, metrics=metrics)
