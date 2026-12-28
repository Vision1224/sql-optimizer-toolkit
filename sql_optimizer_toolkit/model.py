"""Immutable analysis model shared by the parser, rules, and reporters."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

SCHEMA_ID = "sqlopt.report/v1"
DEMO_SCHEMA_ID = "sqlopt.demo/v1"
COMPARISON_SCHEMA_ID = "sqlopt.comparison/v1"

SEVERITIES: tuple[str, ...] = ("critical", "high", "medium", "low", "info")
SEVERITY_RANK: dict[str, int] = {name: index for index, name in enumerate(SEVERITIES)}
SEVERITY_LABEL: dict[str, str] = {name: name.upper() for name in SEVERITIES}

SCAN_OPERATORS = frozenset(
    {
        "Table Scan",
        "Clustered Index Scan",
        "Index Scan",
        "Columnstore Index Scan",
        "Remote Scan",
    }
)
KEY_LOOKUP_OPERATORS = frozenset({"Key Lookup", "RID Lookup"})
SPILL_WARNINGS = frozenset({"SpillToTempDb", "SortSpillDetails", "HashSpillDetails"})


@dataclass(frozen=True, slots=True)
class Finding:
    code: str
    severity: str
    title: str
    detail: str
    recommendation: str | None = None
    statement_id: int | None = None
    node_id: int | None = None
    evidence: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.severity not in SEVERITY_RANK:
            raise ValueError(f"unknown severity: {self.severity!r}")
        object.__setattr__(self, "evidence", dict(self.evidence))

    def sort_key(self) -> tuple[Any, ...]:
        return (
            SEVERITY_RANK[self.severity],
            self.code,
            self.statement_id if self.statement_id is not None else -1,
            self.node_id if self.node_id is not None else -1,
            self.title,
        )

    def to_canonical(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "title": self.title,
            "detail": self.detail,
            "recommendation": self.recommendation,
            "statement_id": self.statement_id,
            "node_id": self.node_id,
            "evidence": dict(self.evidence),
        }


@dataclass(frozen=True, slots=True)
class StatementInfo:
    statement_id: int
    text: str
    statement_type: str | None
    estimated_cost: float
    estimated_rows: float | None
    optimization_level: str | None
    early_abort_reason: str | None
    query_hash: str | None
    plan_hash: str | None
    operator_count: int

    def to_canonical(self) -> dict[str, Any]:
        return {
            "statement_id": self.statement_id,
            "text": self.text,
            "statement_type": self.statement_type,
            "estimated_cost": self.estimated_cost,
            "estimated_rows": self.estimated_rows,
            "optimization_level": self.optimization_level,
            "early_abort_reason": self.early_abort_reason,
            "query_hash": self.query_hash,
            "plan_hash": self.plan_hash,
            "operator_count": self.operator_count,
        }


@dataclass(frozen=True, slots=True)
class OperatorInfo:
    statement_id: int
    node_id: int
    physical_op: str
    logical_op: str
    estimated_rows: float | None
    estimated_subtree_cost: float | None
    estimate_cpu: float | None
    estimate_io: float | None
    avg_row_size: float | None
    parallel: bool
    actual_rows: float | None
    actual_executions: float | None
    cost_percent: float | None
    object_name: str | None
    index_name: str | None
    child_count: int
    max_executions: float | None = None
    expressions: tuple[str, ...] = ()
    is_lookup: bool = False
    estimated_rows_read: float | None = None
    table_cardinality: float | None = None
    actual_rows_read: float | None = None
    udf_functions: tuple[str, ...] = ()

    def to_canonical(self) -> dict[str, Any]:
        return {
            "statement_id": self.statement_id,
            "node_id": self.node_id,
            "physical_op": self.physical_op,
            "logical_op": self.logical_op,
            "estimated_rows": self.estimated_rows,
            "estimated_subtree_cost": self.estimated_subtree_cost,
            "estimate_cpu": self.estimate_cpu,
            "estimate_io": self.estimate_io,
            "avg_row_size": self.avg_row_size,
            "parallel": self.parallel,
            "actual_rows": self.actual_rows,
            "actual_executions": self.actual_executions,
            "cost_percent": self.cost_percent,
            "object_name": self.object_name,
            "index_name": self.index_name,
            "expressions": list(self.expressions),
            "is_lookup": self.is_lookup,
            "estimated_rows_read": self.estimated_rows_read,
            "table_cardinality": self.table_cardinality,
            "actual_rows_read": self.actual_rows_read,
            "udf_functions": list(self.udf_functions),
        }


@dataclass(frozen=True, slots=True)
class MissingIndex:
    impact: float
    database: str
    schema: str
    table: str
    equality_columns: tuple[str, ...]
    inequality_columns: tuple[str, ...]
    include_columns: tuple[str, ...]
    ddl: str

    def to_canonical(self) -> dict[str, Any]:
        return {
            "impact": self.impact,
            "database": self.database,
            "schema": self.schema,
            "table": self.table,
            "equality_columns": list(self.equality_columns),
            "inequality_columns": list(self.inequality_columns),
            "include_columns": list(self.include_columns),
            "ddl": self.ddl,
        }


@dataclass(frozen=True, slots=True)
class WarningInfo:
    statement_id: int
    node_id: int | None
    kind: str
    attributes: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "attributes", dict(self.attributes))

    def to_canonical(self) -> dict[str, Any]:
        return {
            "statement_id": self.statement_id,
            "node_id": self.node_id,
            "kind": self.kind,
            "attributes": dict(self.attributes),
        }


@dataclass(frozen=True, slots=True)
class ParameterInfo:
    statement_id: int
    name: str
    data_type: str | None
    compiled_value: str | None
    runtime_value: str | None = None

    def to_canonical(self) -> dict[str, Any]:
        return {
            "statement_id": self.statement_id,
            "name": self.name,
            "data_type": self.data_type,
            "compiled_value": self.compiled_value,
            "runtime_value": self.runtime_value,
        }


@dataclass(frozen=True, slots=True)
class ParsedPlan:
    source: str
    statements: tuple[StatementInfo, ...]
    operators: tuple[OperatorInfo, ...]
    warnings: tuple[WarningInfo, ...]
    missing_indexes: tuple[MissingIndex, ...]
    parameters: tuple[ParameterInfo, ...]
    degree_of_parallelism: int | None
    total_estimated_cost: float
    truncated: bool
    literals_redacted: bool = True


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    findings: tuple[Finding, ...]
    findings_truncated: bool
    metrics: Mapping[str, int]

    def __post_init__(self) -> None:
        object.__setattr__(self, "metrics", dict(self.metrics))

    def severity_counts(self) -> dict[str, int]:
        counts = {name: 0 for name in SEVERITIES}
        for finding in self.findings:
            counts[finding.severity] += 1
        return counts


@dataclass(frozen=True, slots=True)
class Comparison:
    baseline: str
    candidate: str
    baseline_cost: float
    candidate_cost: float
    delta_pct: float
    verdict: str
    threshold_pct: float
    changes: tuple[Mapping[str, Any], ...]
    baseline_summary: Mapping[str, int]
    candidate_summary: Mapping[str, int]
    baseline_metrics: Mapping[str, int]
    candidate_metrics: Mapping[str, int]

    def to_canonical(self) -> dict[str, Any]:
        return {
            "schema": COMPARISON_SCHEMA_ID,
            "baseline": self.baseline,
            "candidate": self.candidate,
            "baseline_cost": self.baseline_cost,
            "candidate_cost": self.candidate_cost,
            "delta_pct": self.delta_pct,
            "verdict": self.verdict,
            "threshold_pct": self.threshold_pct,
            "changes": [dict(change) for change in self.changes],
            "baseline_summary": dict(self.baseline_summary),
            "candidate_summary": dict(self.candidate_summary),
            "baseline_metrics": dict(self.baseline_metrics),
            "candidate_metrics": dict(self.candidate_metrics),
        }
