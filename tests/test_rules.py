from __future__ import annotations

from sql_optimizer_toolkit.parser import parse_plan
from sql_optimizer_toolkit.rules import RuleConfig, analyze


def _warning(kind: str, attrs: str = "") -> str:
    return f"<Warnings><{kind} {attrs}/></Warnings>"


def test_baseline_findings_cover_the_expected_failure_modes(baseline_path):
    result = analyze(parse_plan(baseline_path))
    codes = {finding.code for finding in result.findings}
    assert {
        "missing-index",
        "table-scan-large",
        "tempdb-spill",
        "implicit-conversion",
        "memory-grant-warning",
        "cardinality-mismatch",
        "optimizer-timeout",
        "cost-hotspot",
        "parameterized-plan",
    } <= codes
    counts = result.severity_counts()
    assert counts["high"] == 6
    assert counts["medium"] == 2
    assert counts["info"] == 2


def test_optimized_plan_has_no_actionable_findings(candidate_path):
    result = analyze(parse_plan(candidate_path))
    assert all(finding.severity == "info" for finding in result.findings)
    assert result.metrics["scan_count"] == 0
    assert result.metrics["spill_count"] == 0


def test_actual_plan_flags_key_lookup_and_cardinality(actual_path):
    result = analyze(parse_plan(actual_path))
    codes = [finding.code for finding in result.findings]
    assert "key-lookup-hot" in codes
    assert codes.count("cardinality-mismatch") == 2
    assert "parameterized-plan" in codes


def test_no_join_predicate_is_critical(plan_factory):
    payload = plan_factory.wrap(
        plan_factory.statement(
            query_plan=plan_factory.query_plan(
                relops=plan_factory.relop(body=_warning("NoJoinPredicate"))
            )
        )
    )
    result = analyze(parse_plan(payload))
    finding = next(item for item in result.findings if item.code == "no-join-predicate")
    assert finding.severity == "critical"


def test_unmatched_index_is_medium(plan_factory):
    payload = plan_factory.wrap(
        plan_factory.statement(
            query_plan=plan_factory.query_plan(
                relops=plan_factory.relop(
                    body=_warning("UnmatchedIndexes", 'Index="[IX_Filtered]"')
                )
            )
        )
    )
    finding = next(item for item in analyze(parse_plan(payload)).findings if item.code == "unmatched-index")
    assert finding.severity == "medium"


def test_scalar_udf_is_medium(plan_factory):
    payload = plan_factory.wrap(
        plan_factory.statement(
            query_plan=plan_factory.query_plan(
                relops=plan_factory.relop(physical="User Defined Function", logical="User Defined Function")
            )
        )
    )
    finding = next(item for item in analyze(parse_plan(payload)).findings if item.code == "scalar-udf")
    assert finding.severity == "medium"


def test_spill_warnings_are_deduplicated(plan_factory):
    warnings = (
        "<Warnings>"
        '<SpillToTempDb SpilledRows="10" />'
        '<SortSpillDetails GrantedMemoryKb="1024" UsedMemoryKb="2048" />'
        "</Warnings>"
    )
    payload = plan_factory.wrap(
        plan_factory.statement(query_plan=plan_factory.query_plan(relops=plan_factory.relop(body=warnings)))
    )
    findings = [item for item in analyze(parse_plan(payload)).findings if item.code == "tempdb-spill"]
    assert len(findings) == 1
    assert "SortSpillDetails" in findings[0].detail


def test_implicit_conversion_warning_and_expression_are_deduplicated(plan_factory):
    warnings = (
        "<Warnings>"
        '<PlanAffectingConvert ConvertIssue="Seek Plan" '
        'Expression="CONVERT_IMPLICIT(int,[T].[A],0)=[@p]" />'
        "</Warnings>"
    )
    scalar = (
        '<ScalarOperator ScalarString="CONVERT_IMPLICIT(int,[T].[A],0)=[@p]" />'
    )
    payload = plan_factory.wrap(
        plan_factory.statement(
            query_plan=plan_factory.query_plan(
                relops=plan_factory.relop(body=warnings + scalar)
            )
        )
    )
    findings = [item for item in analyze(parse_plan(payload)).findings if item.code == "implicit-conversion"]
    assert len(findings) == 1
    assert findings[0].severity == "high"


def test_missing_index_severity_uses_impact(plan_factory):
    groups = []
    for table, impact in (("T1", 20), ("T2", 5), ("T3", 0.5)):
        groups.append(
            f'<MissingIndexGroup Impact="{impact}">'
            f'<MissingIndex Database="[db]" Schema="[dbo]" Table="[{table}]">'
            '<ColumnGroup Usage="EQUALITY"><Column Name="[A]" /></ColumnGroup>'
            "</MissingIndex></MissingIndexGroup>"
        )
    missing = "<MissingIndexes>" + "".join(groups) + "</MissingIndexes>"
    payload = plan_factory.wrap(
        plan_factory.statement(query_plan=plan_factory.query_plan(extra=missing, relops=plan_factory.relop()))
    )
    findings = {item.title: item.severity for item in analyze(parse_plan(payload)).findings
                if item.code == "missing-index"}
    assert findings["Missing index on db.dbo.T1"] == "high"
    assert findings["Missing index on db.dbo.T2"] == "medium"
    assert findings["Missing index on db.dbo.T3"] == "low"


def test_large_scan_threshold_is_configurable(baseline_path):
    parsed = parse_plan(baseline_path)
    result = analyze(parsed, RuleConfig(large_scan_rows=10_000_000))
    assert not any(finding.code == "table-scan-large" for finding in result.findings)


def test_max_findings_truncates(baseline_path):
    result = analyze(parse_plan(baseline_path), RuleConfig(max_findings=3))
    assert len(result.findings) == 3
    assert result.findings_truncated is True


def test_findings_are_sorted_by_severity(baseline_path):
    result = analyze(parse_plan(baseline_path))
    ranks = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    values = [ranks[finding.severity] for finding in result.findings]
    assert values == sorted(values)


def test_metrics_describe_the_plan(baseline_path):
    result = analyze(parse_plan(baseline_path))
    assert result.metrics == {
        "statement_count": 1,
        "operator_count": 4,
        "scan_count": 2,
        "key_lookup_count": 0,
        "spill_count": 1,
        "implicit_conversion_count": 1,
        "missing_index_count": 1,
        "parameter_count": 1,
    }


def test_unknown_warning_is_low_severity(plan_factory):
    payload = plan_factory.wrap(
        plan_factory.statement(
            query_plan=plan_factory.query_plan(
                relops=plan_factory.relop(body=_warning("FutureWarning", 'Detail="x"'))
            )
        )
    )
    finding = next(item for item in analyze(parse_plan(payload)).findings if item.code == "plan-warning")
    assert finding.severity == "low"


def test_configuration_rejects_bad_thresholds():
    import pytest

    with pytest.raises(ValueError):
        RuleConfig(large_scan_rows=0)
    with pytest.raises(ValueError):
        RuleConfig(max_findings=0)
