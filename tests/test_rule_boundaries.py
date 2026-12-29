"""Boundary tests for every rule threshold and rule condition.

All plans here are synthetic ``ParsedPlan`` objects. The tests assert exact
finding codes and severities so that a changed comparison operator or a moved
boundary is visible.
"""

from __future__ import annotations

import pytest

from sql_optimizer_toolkit.model import (
    MissingIndex,
    OperatorInfo,
    ParameterInfo,
    ParsedPlan,
    StatementInfo,
    WarningInfo,
)
from sql_optimizer_toolkit.rules import RuleConfig, analyze


def _statement(
    *,
    statement_id: int = 1,
    early_abort_reason: str | None = None,
) -> StatementInfo:
    return StatementInfo(
        statement_id=statement_id,
        text="SELECT 1",
        statement_type="SELECT",
        estimated_cost=1.0,
        estimated_rows=1.0,
        optimization_level="FULL",
        early_abort_reason=early_abort_reason,
        query_hash=None,
        plan_hash=None,
        operator_count=1,
    )


def _operator(**overrides) -> OperatorInfo:
    values = {
        "statement_id": 1,
        "node_id": 0,
        "physical_op": "Index Seek",
        "logical_op": "Index Seek",
        "estimated_rows": 1.0,
        "estimated_subtree_cost": 1.0,
        "estimate_cpu": None,
        "estimate_io": None,
        "avg_row_size": None,
        "parallel": False,
        "actual_rows": None,
        "actual_executions": None,
        "cost_percent": 0.0,
        "object_name": None,
        "index_name": None,
        "child_count": 1,
        "max_executions": None,
        "expressions": (),
        "is_lookup": False,
        "estimated_rows_read": None,
        "table_cardinality": None,
        "actual_rows_read": None,
        "udf_functions": (),
    }
    values.update(overrides)
    return OperatorInfo(**values)


def _plan(
    *,
    operators: tuple[OperatorInfo, ...] = (),
    warnings: tuple[WarningInfo, ...] = (),
    missing_indexes: tuple[MissingIndex, ...] = (),
    parameters: tuple[ParameterInfo, ...] = (),
    early_abort_reason: str | None = None,
) -> ParsedPlan:
    return ParsedPlan(
        source="synthetic.sqlplan",
        statements=(_statement(early_abort_reason=early_abort_reason),),
        operators=operators,
        warnings=warnings,
        missing_indexes=missing_indexes,
        parameters=parameters,
        degree_of_parallelism=None,
        total_estimated_cost=1.0,
        truncated=False,
    )


def _codes(plan: ParsedPlan, config: RuleConfig | None = None) -> list[str]:
    return [finding.code for finding in analyze(plan, config).findings]


def _single(plan: ParsedPlan, code: str, config: RuleConfig | None = None):
    matching = [finding for finding in analyze(plan, config).findings if finding.code == code]
    assert len(matching) == 1
    return matching[0]


# --------------------------------------------------------------------------- #
# table-scan-large: rows_read >= large_scan_rows
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "field",
    ("actual_rows_read", "estimated_rows_read", "table_cardinality", "estimated_rows"),
)
def test_large_scan_includes_the_exact_threshold_for_every_rows_read_source(field):
    config = RuleConfig(large_scan_rows=100.0)

    at_boundary = _operator(physical_op="Table Scan", **{field: 100.0})
    above_boundary = _operator(physical_op="Table Scan", **{field: 100.0001})
    below_boundary = _operator(physical_op="Table Scan", **{field: 99.9999})

    assert _codes(_plan(operators=(at_boundary,)), config) == ["table-scan-large"]
    assert _codes(_plan(operators=(above_boundary,)), config) == ["table-scan-large"]
    assert _codes(_plan(operators=(below_boundary,)), config) == []


def test_large_scan_does_not_fire_for_a_lookup_at_the_same_rows_read():
    config = RuleConfig(large_scan_rows=100.0)
    lookup = _operator(
        physical_op="Table Scan",
        is_lookup=True,
        estimated_rows_read=100.0,
    )
    assert _codes(_plan(operators=(lookup,)), config) == []


# --------------------------------------------------------------------------- #
# key-lookup-hot: observed >= key_lookup_rows
# --------------------------------------------------------------------------- #


def test_key_lookup_includes_the_exact_threshold_and_is_quiet_below_it():
    config = RuleConfig(key_lookup_rows=100.0)
    at_boundary = _operator(
        physical_op="Index Seek",
        is_lookup=True,
        estimated_rows=100.0,
        child_count=1,
    )
    above_boundary = _operator(
        physical_op="Index Seek",
        is_lookup=True,
        estimated_rows=100.0001,
        child_count=1,
    )
    below_boundary = _operator(
        physical_op="Index Seek",
        is_lookup=True,
        estimated_rows=99.9999,
        child_count=1,
    )

    assert _codes(_plan(operators=(at_boundary,)), config) == ["key-lookup-hot"]
    assert _codes(_plan(operators=(above_boundary,)), config) == ["key-lookup-hot"]
    assert _codes(_plan(operators=(below_boundary,)), config) == []


def test_key_lookup_physical_operator_condition_matches_the_threshold_boundary():
    config = RuleConfig(key_lookup_rows=100.0)
    at_boundary = _operator(
        physical_op="Key Lookup",
        is_lookup=False,
        estimated_rows=100.0,
        child_count=1,
    )
    below_boundary = _operator(
        physical_op="Key Lookup",
        is_lookup=False,
        estimated_rows=99.9999,
        child_count=1,
    )
    assert _codes(_plan(operators=(at_boundary,)), config) == ["key-lookup-hot"]
    assert _codes(_plan(operators=(below_boundary,)), config) == []


# --------------------------------------------------------------------------- #
# cardinality-mismatch: actual rows per execution and ratio boundaries
# --------------------------------------------------------------------------- #


def test_cardinality_min_actual_rows_is_inclusive():
    config = RuleConfig(cardinality_min_actual=100.0, cardinality_factor=10.0)
    at_boundary = _operator(
        estimated_rows=1.0,
        actual_rows=100.0,
        actual_executions=1.0,
        child_count=0,
    )
    above_boundary = _operator(
        estimated_rows=1.0,
        actual_rows=100.0001,
        actual_executions=1.0,
        child_count=0,
    )
    below_boundary = _operator(
        estimated_rows=1.0,
        actual_rows=99.9999,
        actual_executions=1.0,
        child_count=0,
    )

    assert _codes(_plan(operators=(at_boundary,)), config) == ["cardinality-mismatch"]
    assert _codes(_plan(operators=(above_boundary,)), config) == ["cardinality-mismatch"]
    assert _codes(_plan(operators=(below_boundary,)), config) == []


def test_cardinality_ratio_is_inclusive_at_the_factor():
    config = RuleConfig(cardinality_min_actual=1.0, cardinality_factor=10.0)
    at_boundary = _operator(
        estimated_rows=10.0,
        actual_rows=100.0,
        actual_executions=1.0,
        child_count=0,
    )
    above_boundary = _operator(
        estimated_rows=10.0,
        actual_rows=100.0001,
        actual_executions=1.0,
        child_count=0,
    )
    below_boundary = _operator(
        estimated_rows=10.0,
        actual_rows=99.9999,
        actual_executions=1.0,
        child_count=0,
    )

    assert _codes(_plan(operators=(at_boundary,)), config) == ["cardinality-mismatch"]
    assert _codes(_plan(operators=(above_boundary,)), config) == ["cardinality-mismatch"]
    assert _codes(_plan(operators=(below_boundary,)), config) == []


def test_cardinality_requires_a_positive_estimate():
    config = RuleConfig(cardinality_min_actual=1.0, cardinality_factor=10.0)
    zero_estimate = _operator(
        estimated_rows=0.0,
        actual_rows=1000.0,
        actual_executions=1.0,
        child_count=0,
    )
    just_positive_estimate = _operator(
        estimated_rows=0.0001,
        actual_rows=1000.0,
        actual_executions=1.0,
        child_count=0,
    )

    assert _codes(_plan(operators=(zero_estimate,)), config) == []
    assert _codes(_plan(operators=(just_positive_estimate,)), config) == ["cardinality-mismatch"]


def test_cardinality_only_considers_leaf_operators():
    config = RuleConfig(cardinality_min_actual=1.0, cardinality_factor=10.0)
    leaf = _operator(
        estimated_rows=1.0,
        actual_rows=100.0,
        actual_executions=1.0,
        child_count=0,
    )
    non_leaf = _operator(
        estimated_rows=1.0,
        actual_rows=100.0,
        actual_executions=1.0,
        child_count=1,
    )

    assert _codes(_plan(operators=(leaf,)), config) == ["cardinality-mismatch"]
    assert _codes(_plan(operators=(non_leaf,)), config) == []


def test_cardinality_treats_one_execution_per_thread_as_one_execution():
    config = RuleConfig(cardinality_min_actual=1.0, cardinality_factor=10.0)
    one_execution = _operator(
        estimated_rows=1.0,
        actual_rows=100.0,
        actual_executions=100.0,
        max_executions=1.0,
        child_count=0,
    )
    more_than_one = _operator(
        estimated_rows=1.0,
        actual_rows=100.0,
        actual_executions=100.0,
        max_executions=1.0001,
        child_count=0,
    )

    assert _codes(_plan(operators=(one_execution,)), config) == ["cardinality-mismatch"]
    assert _codes(_plan(operators=(more_than_one,)), config) == []


# --------------------------------------------------------------------------- #
# missing-index: impact severity boundaries
# --------------------------------------------------------------------------- #


def _missing_index(table: str, impact: float) -> MissingIndex:
    return MissingIndex(
        impact=impact,
        database="db",
        schema="dbo",
        table=table,
        equality_columns=("A",),
        inequality_columns=(),
        include_columns=(),
        ddl="",
    )


@pytest.mark.parametrize(
    "impact,expected_severity",
    (
        (10.0001, "high"),
        (10.0, "high"),
        (9.9999, "medium"),
        (1.0001, "medium"),
        (1.0, "medium"),
        (0.9999, "low"),
    ),
)
def test_missing_index_severity_boundaries(impact, expected_severity):
    plan = _plan(missing_indexes=(_missing_index("T", impact),))
    finding = _single(plan, "missing-index", RuleConfig())
    assert finding.severity == expected_severity


# --------------------------------------------------------------------------- #
# cost-hotspot: top cost_percent >= hotspot_percent
# --------------------------------------------------------------------------- #


def test_cost_hotspot_includes_the_exact_threshold():
    config = RuleConfig(hotspot_percent=30.0)
    at_boundary = _operator(physical_op="Sort", cost_percent=30.0, child_count=1)
    above_boundary = _operator(physical_op="Sort", cost_percent=30.0001, child_count=1)
    below_boundary = _operator(physical_op="Sort", cost_percent=29.9999, child_count=1)

    assert _codes(_plan(operators=(at_boundary,)), config) == ["cost-hotspot"]
    assert _codes(_plan(operators=(above_boundary,)), config) == ["cost-hotspot"]
    assert _codes(_plan(operators=(below_boundary,)), config) == []


# --------------------------------------------------------------------------- #
# max-findings: truncation starts above max_findings
# --------------------------------------------------------------------------- #


def test_max_findings_is_not_truncated_at_the_exact_boundary_and_truncates_below_it():
    plan = _plan(
        missing_indexes=(
            _missing_index("T1", 1.0),
            _missing_index("T2", 1.0),
            _missing_index("T3", 1.0),
        )
    )
    at_boundary = analyze(plan, RuleConfig(max_findings=3))
    below_boundary = analyze(plan, RuleConfig(max_findings=2))

    assert [finding.code for finding in at_boundary.findings] == ["missing-index"] * 3
    assert at_boundary.findings_truncated is False
    assert [finding.code for finding in below_boundary.findings] == ["missing-index"] * 2
    assert below_boundary.findings_truncated is True


# --------------------------------------------------------------------------- #
# condition-only rule branches
# --------------------------------------------------------------------------- #


def test_scalar_udf_condition_boundary():
    udf_operator = _operator(physical_op="User Defined Function", child_count=1)
    udf_expression = _operator(udf_functions=("[dbo].[fn]",), child_count=1)
    plain_operator = _operator(physical_op="Index Seek", child_count=1)

    assert _codes(_plan(operators=(udf_operator,))) == ["scalar-udf"]
    assert _codes(_plan(operators=(udf_expression,))) == ["scalar-udf"]
    assert _codes(_plan(operators=(plain_operator,))) == []


def test_implicit_conversion_condition_boundary():
    warning = WarningInfo(
        statement_id=1,
        node_id=0,
        kind="PlanAffectingConvert",
        attributes={"ConvertIssue": "Seek Plan", "Expression": "CONVERT_IMPLICIT(int,[T].[A],0)"},
    )
    expression = _operator(
        expressions=("CONVERT_IMPLICIT(int,[T].[A],0)=[@p]",),
        child_count=1,
    )
    plain = _operator(child_count=1)

    assert _codes(_plan(operators=(_operator(),), warnings=(warning,))) == ["implicit-conversion"]
    assert _codes(_plan(operators=(expression,))) == ["implicit-conversion"]
    assert _codes(_plan(operators=(plain,))) == []


def test_warning_rule_branches_are_exact():
    warning_cases = (
        ("NoJoinPredicate", {}, "no-join-predicate"),
        ("MemoryGrantWarning", {"GrantWarningKind": "ExcessiveGrant"}, "memory-grant-warning"),
        ("UnmatchedIndexes", {"Index": "[IX]"}, "unmatched-index"),
        ("Wait", {"WaitType": "[CXPACKET]"}, "plan-wait"),
        ("FutureWarning", {"Detail": "x"}, "plan-warning"),
        ("SpillToTempDb", {"SpillLevel": "1"}, "tempdb-spill"),
    )
    for kind, attributes, expected_code in warning_cases:
        warning = WarningInfo(statement_id=1, node_id=0, kind=kind, attributes=attributes)
        assert _codes(_plan(warnings=(warning,))) == [expected_code]


def test_optimizer_reason_conditions_are_exact():
    assert _codes(_plan(early_abort_reason="TimeOut")) == ["optimizer-timeout"]
    assert _codes(_plan(early_abort_reason="GoodEnoughPlanFound")) == ["optimizer-early-abort"]
    assert _codes(_plan(early_abort_reason="SomethingElse")) == ["optimizer-early-abort"]
    assert _codes(_plan(early_abort_reason=None)) == []


def test_parameterized_plan_condition_boundary():
    parameter = ParameterInfo(
        statement_id=1,
        name="@p",
        data_type="int",
        compiled_value="[redacted]",
        runtime_value="[redacted]",
    )
    assert _codes(_plan(parameters=(parameter,))) == ["parameterized-plan"]
    assert _codes(_plan(parameters=())) == []


# --------------------------------------------------------------------------- #
# RuleConfig validation boundaries
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "field",
    ("large_scan_rows", "key_lookup_rows", "cardinality_factor", "cardinality_min_actual", "hotspot_percent"),
)
def test_positive_thresholds_reject_zero_and_accept_the_smallest_positive_value(field):
    with pytest.raises(ValueError):
        RuleConfig(**{field: 0})
    assert getattr(RuleConfig(**{field: 0.0001}), field) == 0.0001


@pytest.mark.parametrize("field", ("missing_index_high_impact", "missing_index_medium_impact"))
def test_missing_index_impact_thresholds_allow_zero_and_reject_negative_values(field):
    assert getattr(RuleConfig(**{field: 0.0}), field) == 0.0
    with pytest.raises(ValueError):
        RuleConfig(**{field: -0.0001})


def test_max_findings_rejects_zero_and_accepts_one():
    with pytest.raises(ValueError):
        RuleConfig(max_findings=0)
    assert RuleConfig(max_findings=1).max_findings == 1
