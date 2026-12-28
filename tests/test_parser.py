from __future__ import annotations

import pytest

from sql_optimizer_toolkit.parser import ParseLimits, parse_plan
from sql_optimizer_toolkit.xmlsafe import PlanError, XmlLimits


def test_baseline_plan_facts(baseline_path):
    parsed = parse_plan(baseline_path)
    assert parsed.total_estimated_cost == pytest.approx(42.5)
    assert parsed.degree_of_parallelism == 4
    assert len(parsed.statements) == 1
    assert len(parsed.operators) == 4
    statement = parsed.statements[0]
    assert statement.statement_id == 1
    assert statement.early_abort_reason == "TimeOut"
    assert statement.query_hash == "0x8A1B2C3D4E5F"
    assert statement.operator_count == 4
    assert {warning.kind for warning in parsed.warnings} == {
        "SpillToTempDb",
        "SortSpillDetails",
        "MemoryGrantWarning",
        "PlanAffectingConvert",
    }
    missing = parsed.missing_indexes[0]
    assert missing.impact == pytest.approx(68.42)
    assert missing.table == "Orders"
    assert missing.equality_columns == ("CustomerEmail",)
    assert missing.inequality_columns == ("OrderDate",)
    assert missing.include_columns == ("CustomerId", "TotalDue")
    assert "CREATE NONCLUSTERED INDEX" in missing.ddl
    assert parsed.parameters[0].name == "@email"
    scan = next(operator for operator in parsed.operators if operator.node_id == 2)
    assert scan.actual_rows == 5000
    assert scan.object_name == "SalesDB.Sales.Orders"
    assert scan.index_name == "PK_Orders"
    assert any("CONVERT_IMPLICIT" in expression for expression in scan.expressions)


def test_optimized_plan_has_no_warnings(candidate_path):
    parsed = parse_plan(candidate_path)
    assert parsed.total_estimated_cost == pytest.approx(3.2)
    assert parsed.degree_of_parallelism == 1
    assert parsed.warnings == ()
    assert parsed.missing_indexes == ()
    assert {operator.physical_op for operator in parsed.operators} == {"Nested Loops", "Index Seek"}


def test_actual_plan_key_lookup(actual_path):
    parsed = parse_plan(actual_path)
    lookup = next(operator for operator in parsed.operators if operator.physical_op == "Key Lookup")
    assert lookup.actual_rows == 25000
    assert lookup.actual_executions == 25000
    assert lookup.estimated_rows == 1
    assert lookup.object_name == "SalesDB.Sales.Checkout"
    assert parsed.parameters[0].name == "@orderId"
    root = next(operator for operator in parsed.operators if operator.node_id == 0)
    assert root.child_count == 2


def test_namespace_is_optional(plan_factory):
    payload = plan_factory.wrap(
        plan_factory.statement(query_plan=plan_factory.query_plan(relops=plan_factory.relop())),
        namespace=False,
    )
    parsed = parse_plan(payload)
    assert parsed.statements[0].statement_id == 1
    assert len(parsed.operators) == 1


def test_multiple_statements_and_operator_counts(plan_factory):
    payload = plan_factory.wrap(
        plan_factory.statement(
            statement_id=1,
            cost="2.0",
            query_plan=plan_factory.query_plan(relops=plan_factory.relop(node_id=0)),
        )
        + plan_factory.statement(
            statement_id=2,
            cost="3.0",
            query_plan=plan_factory.query_plan(
                relops=plan_factory.relop(node_id=0, children=plan_factory.relop(node_id=1))
            ),
        )
    )
    parsed = parse_plan(payload)
    assert [statement.operator_count for statement in parsed.statements] == [1, 2]
    assert parsed.total_estimated_cost == pytest.approx(5.0)


def test_statement_without_query_plan(plan_factory):
    parsed = parse_plan(plan_factory.wrap(plan_factory.statement(cost="0.5")))
    assert parsed.operators == ()
    assert parsed.statements[0].operator_count == 0
    assert parsed.total_estimated_cost == pytest.approx(0.5)


def test_plan_without_statements_is_rejected():
    with pytest.raises(PlanError) as excinfo:
        parse_plan(b"<ShowPlanXML><BatchSequence/></ShowPlanXML>")
    assert excinfo.value.code == "no_statements"


def test_operator_limit_truncates(baseline_path):
    parsed = parse_plan(baseline_path, limits=ParseLimits(max_operators=2))
    assert parsed.truncated is True
    assert len(parsed.operators) == 2


def test_statement_limit_truncates(plan_factory):
    payload = plan_factory.wrap(
        plan_factory.statement(statement_id=1) + plan_factory.statement(statement_id=2)
    )
    parsed = parse_plan(payload, limits=ParseLimits(max_statements=1))
    assert parsed.truncated is True
    assert len(parsed.statements) == 1


def test_text_limit_truncates(plan_factory):
    text = "SELECT " + "x" * 200
    parsed = parse_plan(
        plan_factory.wrap(plan_factory.statement(text=text)),
        limits=ParseLimits(max_text_chars=40),
    )
    assert len(parsed.statements[0].text) == 40
    assert parsed.statements[0].text.endswith("[truncated]")


def test_malformed_numbers_are_ignored(plan_factory):
    payload = plan_factory.wrap(
        plan_factory.statement(
            cost="not-a-number",
            rows="also-bad",
            query_plan=plan_factory.query_plan(relops=plan_factory.relop(rows="bad", cost="bad")),
        )
    )
    parsed = parse_plan(payload)
    assert parsed.statements[0].estimated_cost == 0.0
    assert parsed.statements[0].estimated_rows is None
    assert parsed.operators[0].estimated_rows is None
    assert parsed.operators[0].estimated_subtree_cost is None


def test_runtime_counters_fallback(plan_factory):
    runtime = (
        "<RunTimeInformation>"
        '<RunTimeCountersPerThread Thread="0" ActualRows="10" ActualExecutions="2"/>'
        '<RunTimeCountersPerThread Thread="1" ActualRows="5" ActualExecutions="3"/>'
        "</RunTimeInformation>"
    )
    payload = plan_factory.wrap(
        plan_factory.statement(
            query_plan=plan_factory.query_plan(relops=plan_factory.relop(body=runtime))
        )
    )
    operator = parse_plan(payload).operators[0]
    assert operator.actual_rows == 15
    assert operator.actual_executions == 5


def test_missing_index_ddl_escapes_identifiers(plan_factory):
    missing = (
        "<MissingIndexes><MissingIndexGroup Impact=\"20\">"
        '<MissingIndex Database="[Sales DB]" Schema="[dbo]" Table="[Order Details]">'
        '<ColumnGroup Usage="EQUALITY"><Column Name="[Order Date]" /></ColumnGroup>'
        '<ColumnGroup Usage="INCLUDE"><Column Name="[Total Due]" /></ColumnGroup>'
        "</MissingIndex></MissingIndexGroup></MissingIndexes>"
    )
    payload = plan_factory.wrap(
        plan_factory.statement(query_plan=plan_factory.query_plan(extra=missing, relops=plan_factory.relop()))
    )
    item = parse_plan(payload).missing_indexes[0]
    assert item.table == "Order Details"
    assert "[Order Details]" in item.ddl
    assert "[Order Date]" in item.ddl
    assert "INCLUDE ([Total Due])" in item.ddl


def test_duplicate_missing_indexes_keep_highest_impact(plan_factory):
    group = (
        '<MissingIndexGroup Impact="{impact}">'
        '<MissingIndex Database="[db]" Schema="[dbo]" Table="[T]">'
        '<ColumnGroup Usage="EQUALITY"><Column Name="[A]" /></ColumnGroup>'
        "</MissingIndex></MissingIndexGroup>"
    )
    missing = "<MissingIndexes>" + group.format(impact=5) + group.format(impact=25) + "</MissingIndexes>"
    payload = plan_factory.wrap(
        plan_factory.statement(query_plan=plan_factory.query_plan(extra=missing, relops=plan_factory.relop()))
    )
    parsed = parse_plan(payload)
    assert len(parsed.missing_indexes) == 1
    assert parsed.missing_indexes[0].impact == 25


def test_limits_must_be_positive():
    with pytest.raises(ValueError):
        ParseLimits(max_operators=0)
    with pytest.raises(ValueError):
        XmlLimits(max_depth=0)
