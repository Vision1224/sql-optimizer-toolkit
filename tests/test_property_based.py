"""Property-based coverage for parsing, comparison, and literal redaction.

The generators build valid SQL fragments and valid ShowPlan documents. Every
assertion checks an exact value or an exact container; none of these tests only
assert a range or a non-negative result.
"""

from __future__ import annotations

from xml.sax.saxutils import escape

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from sql_optimizer_toolkit.compare import compare_reports
from sql_optimizer_toolkit.parser import parse_plan
from sql_optimizer_toolkit.util import REDACTION_MARKER, redact_literals

NAMESPACE = "http://schemas.microsoft.com/sqlserver/2004/07/showplan"
M = REDACTION_MARKER

_STRING_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _-.,:$€£"
_IDENTIFIER_START = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_@#"
_IDENTIFIER_REST = _IDENTIFIER_START + "0123456789$"
_BRACKET_CHARS = _IDENTIFIER_REST + " .-"
_COMMENT_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _-.,:$€£"
_SEPARATORS = (" ", " = ", ", ", "\n", " AND ", " + ", "(", ")")


def _attr(value: str) -> str:
    return escape(value, {'"': "&quot;"})


def _wrap(statements: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-16"?>'
        f'<ShowPlanXML xmlns="{NAMESPACE}"><BatchSequence><Batch><Statements>'
        f"{statements}</Statements></Batch></BatchSequence></ShowPlanXML>"
    ).encode("utf-16")


@st.composite
def _string_token(draw):
    body = draw(st.text(alphabet=_STRING_CHARS + "'", max_size=12))
    prefix = draw(st.sampled_from(("", "N", "n")))
    text = f"{prefix}'{body.replace(chr(39), chr(39) * 2)}'"
    return text, M, M


@st.composite
def _number_token(draw):
    kind = draw(st.sampled_from(("integer", "decimal", "exponent", "hex", "signed")))
    if kind == "integer":
        text = str(draw(st.integers(min_value=0, max_value=10**9)))
        return text, M, text
    if kind == "decimal":
        whole = draw(st.integers(min_value=0, max_value=10**6))
        fraction = draw(st.integers(min_value=0, max_value=999))
        text = f"{whole}.{fraction:03d}"
        return text, M, text
    if kind == "exponent":
        mantissa = str(draw(st.integers(min_value=1, max_value=10**6)))
        sign = draw(st.sampled_from(("", "+", "-")))
        exponent = str(draw(st.integers(min_value=0, max_value=99)))
        text = f"{mantissa}e{sign}{exponent}"
        return text, M, text
    if kind == "hex":
        text = f"0x{draw(st.integers(min_value=0, max_value=0xFFFFFFFF)):X}"
        return text, M, text
    sign = draw(st.sampled_from(("-", "+")))
    text = f"{sign}{draw(st.integers(min_value=0, max_value=10**6))}"
    return text, f"{sign}{M}", text


@st.composite
def _money_token(draw):
    currency = draw(st.sampled_from(("$", "€", "£", "¥", "₽")))
    sign = draw(st.sampled_from(("", "-", "+")))
    whole = draw(st.integers(min_value=0, max_value=9_999_999))
    fraction = draw(st.sampled_from(("", ".00", ".25", ".56", ".99")))
    style = draw(st.sampled_from(("plain", "comma_dot", "dot_comma", "sign_after")))
    if style == "comma_dot":
        text = f"{sign}{currency}{whole:,}{fraction}"
    elif style == "dot_comma":
        whole_text = f"{whole:,}".replace(",", ".")
        fraction_text = "" if not fraction else "," + fraction[1:]
        text = f"{sign}{currency}{whole_text}{fraction_text}"
    elif style == "sign_after":
        text = f"{currency}{sign}{whole}{fraction}"
    else:
        text = f"{sign}{currency}{whole}{fraction}"
    return text, M, text


@st.composite
def _comment_token(draw):
    body = draw(st.text(alphabet=_COMMENT_CHARS, max_size=12))
    if draw(st.booleans()):
        return f"--{body}\n", M + "\n", M + "\n"
    return f"/*{body}*/", M, M


@st.composite
def _identifier_token(draw):
    plain = draw(st.sampled_from(_IDENTIFIER_START)) + draw(
        st.text(alphabet=_IDENTIFIER_REST, max_size=11)
    )
    bracket_body = draw(st.text(alphabet=_BRACKET_CHARS + "]", max_size=12))
    if draw(st.booleans()):
        escaped = bracket_body.replace("]", "]]")
        return f"[{escaped}]", f"[{escaped}]", f"[{escaped}]"
    return plain, plain, plain


@st.composite
def _quoted_identifier_token(draw):
    body = draw(st.text(alphabet=_STRING_CHARS + '"', max_size=12))
    escaped = body.replace('"', '""')
    text = f'"{escaped}"'
    return text, text, text


_REDACTION_TOKEN = st.one_of(
    _string_token(),
    _number_token(),
    _money_token(),
    _comment_token(),
    _identifier_token(),
    _quoted_identifier_token(),
)


def _join_tokens(tokens, separators):
    text = tokens[0][0]
    expected = tokens[0][1]
    numbers_kept = tokens[0][2]
    for (token, token_expected, token_kept), separator in zip(tokens[1:], separators):
        text += separator + token
        expected += separator + token_expected
        numbers_kept += separator + token_kept
    return text, expected, numbers_kept


@settings(max_examples=80, deadline=None)
@given(
    tokens=st.lists(_REDACTION_TOKEN, min_size=1, max_size=8),
    separators=st.lists(st.sampled_from(_SEPARATORS), min_size=8, max_size=8),
)
def test_redaction_generated_tokens_match_exact_expected_text(tokens, separators):
    text, expected, numbers_kept = _join_tokens(tokens, separators)
    assert redact_literals(text) == expected
    assert redact_literals(text, redact_numbers=False) == numbers_kept


@settings(max_examples=60, deadline=None)
@given(
    tokens=st.lists(_quoted_identifier_token(), min_size=1, max_size=6),
    separators=st.lists(st.sampled_from(_SEPARATORS), min_size=6, max_size=6),
)
def test_quoted_identifier_false_redacts_generated_quoted_tokens(tokens, separators):
    text, expected, _ = _join_tokens(tokens, separators)
    assert redact_literals(text, quoted_identifier=True) == expected
    assert redact_literals(text, quoted_identifier=False) == _separator_joined_markers(tokens, separators)


def _separator_joined_markers(tokens, separators):
    result = M
    for _token, separator in zip(tokens[1:], separators):
        result += separator + M
    return result


_SCALARS = (
    ("Col1 = 42", f"Col1 = {M}"),
    ("Name = 'secret'", f"Name = {M}"),
    ("CONVERT_IMPLICIT(int,[a],0)=1", f"CONVERT_IMPLICIT(int,[a],{M})={M}"),
)

_OPERATOR_SPEC = st.fixed_dictionaries(
    {
        "node_id": st.integers(min_value=0, max_value=20),
        "physical": st.sampled_from(
            ("Table Scan", "Clustered Index Scan", "Clustered Index Seek", "Nested Loops", "Sort")
        ),
        "logical": st.sampled_from(
            ("Table Scan", "Clustered Index Scan", "Clustered Index Seek", "Inner Join", "Sort")
        ),
        "estimated_rows": st.integers(min_value=0, max_value=1_000_000),
        "cost": st.sampled_from((1, 2, 4, 8)),
        "parallel": st.booleans(),
        "lookup": st.booleans(),
        "with_object": st.booleans(),
        "scalar": st.one_of(st.none(), st.sampled_from(_SCALARS)),
        "udf": st.booleans(),
        "threads": st.lists(
            st.tuples(
                st.integers(min_value=0, max_value=10_000),
                st.integers(min_value=0, max_value=10_000),
                st.integers(min_value=0, max_value=10),
            ),
            max_size=4,
        ),
    }
)


def _relop_xml(node_id: int, spec: dict) -> str:
    attributes = (
        f'NodeId="{node_id}" PhysicalOp="{_attr(spec["physical"])}" '
        f'LogicalOp="{_attr(spec["logical"])}" EstimateRows="{spec["estimated_rows"]}" '
        f'EstimatedTotalSubtreeCost="{spec["cost"]}" '
        f'Parallel="{"true" if spec["parallel"] else "false"}"'
    )
    body = []
    if spec["lookup"]:
        object_xml = ""
        if spec["with_object"]:
            object_xml = (
                '<Object Database="[db]" Schema="[dbo]" Table="[T]" Index="[IX]" />'
            )
        body.append(f'<IndexScan Lookup="true">{object_xml}</IndexScan>')
    elif spec["with_object"]:
        body.append(
            '<TableScan><Object Database="[db]" Schema="[dbo]" Table="[T]" /></TableScan>'
        )
    if spec["scalar"] is not None:
        raw = spec["scalar"][0]
        body.append(
            f'<Predicate><ScalarOperator ScalarString="{_attr(raw)}" /></Predicate>'
        )
    if spec["udf"]:
        body.append(
            "<ComputeScalar><ScalarOperator>"
            '<UserDefinedFunction FunctionName="[dbo].[fn]" />'
            "</ScalarOperator></ComputeScalar>"
        )
    if spec["threads"]:
        counters = "".join(
            f'<RunTimeCountersPerThread Thread="{index}" ActualRows="{rows}" '
            f'ActualRowsRead="{rows_read}" ActualExecutions="{executions}" />'
            for index, (rows, rows_read, executions) in enumerate(spec["threads"])
        )
        body.append(f"<RunTimeInformation>{counters}</RunTimeInformation>")
    return f'<RelOp {attributes}>{"".join(body)}</RelOp>'


@settings(max_examples=60, deadline=None)
@given(
    specs=st.lists(_OPERATOR_SPEC, min_size=1, max_size=5),
    statement_id=st.integers(min_value=1, max_value=20),
    statement_rows=st.integers(min_value=0, max_value=1000),
    degree_of_parallelism=st.integers(min_value=1, max_value=8),
)
def test_parse_generated_plan_fields_exact(
    specs, statement_id, statement_rows, degree_of_parallelism
):
    total_cost = sum(spec["cost"] for spec in specs)
    text = "SELECT 'secret' FROM dbo.T WHERE id = 42"
    expected_text = f"SELECT {M} FROM dbo.T WHERE id = {M}"
    relops = "".join(_relop_xml(spec["node_id"], spec) for spec in specs)
    statements = (
        f'<StmtSimple StatementId="{statement_id}" StatementText="{_attr(text)}" '
        f'StatementSubTreeCost="{total_cost}" StatementEstRows="{statement_rows}">'
        f'<QueryPlan DegreeOfParallelism="{degree_of_parallelism}">{relops}</QueryPlan>'
        "</StmtSimple>"
    )
    parsed = parse_plan(_wrap(statements))

    assert len(parsed.statements) == 1
    statement = parsed.statements[0]
    assert statement.statement_id == statement_id
    assert statement.text == expected_text
    assert statement.statement_type is None
    assert statement.estimated_cost == float(total_cost)
    assert statement.estimated_rows == float(statement_rows)
    assert statement.optimization_level is None
    assert statement.early_abort_reason is None
    assert statement.query_hash is None
    assert statement.plan_hash is None
    assert statement.operator_count == len(specs)
    assert len(parsed.operators) == len(specs)
    assert parsed.total_estimated_cost == float(total_cost)
    assert parsed.degree_of_parallelism == degree_of_parallelism
    assert parsed.truncated is False
    assert parsed.literals_redacted is True

    for spec, operator in zip(specs, parsed.operators):
        assert operator.statement_id == statement_id
        assert operator.node_id == spec["node_id"]
        assert operator.physical_op == spec["physical"]
        assert operator.logical_op == spec["logical"]
        assert operator.estimated_rows == float(spec["estimated_rows"])
        assert operator.estimated_subtree_cost == float(spec["cost"])
        assert operator.estimate_cpu is None
        assert operator.estimate_io is None
        assert operator.avg_row_size is None
        assert operator.parallel is spec["parallel"]
        assert operator.is_lookup is spec["lookup"]
        assert operator.child_count == 0
        assert operator.cost_percent == pytest.approx(
            (float(spec["cost"]) / float(total_cost)) * 100.0
        )
        expected_object = "db.dbo.T" if spec["with_object"] else None
        expected_index = "IX" if spec["lookup"] and spec["with_object"] else None
        assert operator.object_name == expected_object
        assert operator.index_name == expected_index
        expected_expressions = () if spec["scalar"] is None else (spec["scalar"][1],)
        assert operator.expressions == expected_expressions
        assert operator.udf_functions == (("[dbo].[fn]",) if spec["udf"] else ())
        assert operator.estimated_rows_read is None
        assert operator.table_cardinality is None
        if spec["threads"]:
            assert operator.actual_rows == float(sum(row for row, _, _ in spec["threads"]))
            assert operator.actual_rows_read == float(
                sum(rows_read for _, rows_read, _ in spec["threads"])
            )
            assert operator.actual_executions == float(
                sum(executions for _, _, executions in spec["threads"])
            )
            assert operator.max_executions == float(
                max(executions for _, _, executions in spec["threads"])
            )
        else:
            assert operator.actual_rows is None
            assert operator.actual_rows_read is None
            assert operator.actual_executions is None
            assert operator.max_executions is None


_WARNING_PAYLOADS = {
    "SpillToTempDb": ' SpillLevel="1"',
    "SortSpillDetails": ' GrantedMemoryKb="10" UsedMemoryKb="20" WritesToTempDb="2"',
    "HashSpillDetails": ' GrantedMemoryKb="10" UsedMemoryKb="20" WritesToTempDb="2"',
    "MemoryGrantWarning": ' GrantWarningKind="ExcessiveGrant"',
    "PlanAffectingConvert": (
        ' ConvertIssue="Cardinality Estimate" '
        'Expression="CONVERT_IMPLICIT(int,[a],0)=42"'
    ),
    "Wait": ' WaitType="[CXPACKET]" WaitTime="10"',
    "ColumnsWithNoStatistics": "",
}

_WARNING_EXPECTED_ATTRIBUTES = {
    "SpillToTempDb": {"SpillLevel": "1"},
    "SortSpillDetails": {
        "GrantedMemoryKb": "10",
        "UsedMemoryKb": "20",
        "WritesToTempDb": "2",
    },
    "HashSpillDetails": {
        "GrantedMemoryKb": "10",
        "UsedMemoryKb": "20",
        "WritesToTempDb": "2",
    },
    "MemoryGrantWarning": {"GrantWarningKind": "ExcessiveGrant"},
    "PlanAffectingConvert": {
        "ConvertIssue": "Cardinality Estimate",
        "Expression": f"CONVERT_IMPLICIT(int,[a],{M})={M}",
    },
    "Wait": {"WaitType": "[CXPACKET]", "WaitTime": "10"},
    "ColumnsWithNoStatistics": {},
}


@settings(max_examples=50, deadline=None)
@given(
    warning_kinds=st.sets(st.sampled_from(tuple(_WARNING_PAYLOADS)), max_size=4),
    no_join_predicate=st.booleans(),
    parameter_types=st.lists(st.sampled_from(("int", "nvarchar(10)")), max_size=3),
    impact=st.sampled_from((1.0, 2.5, 12.5)),
)
def test_parse_generated_warnings_parameters_and_missing_indexes_exact(
    warning_kinds, no_join_predicate, parameter_types, impact
):
    warning_children = []
    expected_warnings = []
    if no_join_predicate:
        expected_warnings.append(("NoJoinPredicate", {"NoJoinPredicate": "true"}))
    for kind in sorted(warning_kinds):
        payload = _WARNING_PAYLOADS[kind]
        if kind == "ColumnsWithNoStatistics":
            warning_children.append(
                f'<{kind}><ColumnReference Database="[db]" Schema="[dbo]" '
                'Table="[T]" Column="[A]" /></' + f"{kind}>"
            )
        else:
            warning_children.append(f"<{kind}{payload} />")
        expected_warnings.append((kind, _WARNING_EXPECTED_ATTRIBUTES[kind]))
    warning_xml = ""
    if warning_children or no_join_predicate:
        warning_attribute = ' NoJoinPredicate="true"' if no_join_predicate else ""
        warning_xml = f'<Warnings{warning_attribute}>{"".join(warning_children)}</Warnings>'

    parameters = "".join(
        f'<ColumnReference Database="[db]" Schema="[dbo]" Table="[T]" Column="@p{index}" '
        f'ParameterDataType="{_attr(data_type)}" ParameterCompiledValue="{index}" '
        f'ParameterRuntimeValue="{index + 1}" />'
        for index, data_type in enumerate(parameter_types)
    )
    missing = (
        '<MissingIndexes><MissingIndexGroup Impact="'
        f'{impact}"><MissingIndex Database="[db]" Schema="[dbo]" Table="[T]">'
        '<ColumnGroup Usage="EQUALITY"><Column Name="[A]" /></ColumnGroup>'
        '<ColumnGroup Usage="INEQUALITY"><Column Name="[B]" /></ColumnGroup>'
        '<ColumnGroup Usage="INCLUDE"><Column Name="[C]" /></ColumnGroup>'
        "</MissingIndex></MissingIndexGroup></MissingIndexes>"
    )
    relop = (
        '<RelOp NodeId="0" PhysicalOp="Table Scan" LogicalOp="Table Scan" '
        f'EstimateRows="1" EstimatedTotalSubtreeCost="1">{warning_xml}</RelOp>'
    )
    statements = (
        '<StmtSimple StatementId="1" StatementText="SELECT 1" '
        f'StatementSubTreeCost="1" StatementEstRows="1"><QueryPlan DegreeOfParallelism="1">'
        f"{missing}{relop}<OutputList>{parameters}</OutputList></QueryPlan></StmtSimple>"
    )
    parsed = parse_plan(_wrap(statements))

    expected_warnings.sort(key=lambda item: item[0])
    assert [(warning.kind, dict(warning.attributes)) for warning in parsed.warnings] == (
        expected_warnings
    )

    assert len(parsed.parameters) == len(parameter_types)
    assert [parameter.name for parameter in parsed.parameters] == [
        f"@p{index}" for index in range(len(parameter_types))
    ]
    assert [parameter.data_type for parameter in parsed.parameters] == parameter_types
    assert [parameter.compiled_value for parameter in parsed.parameters] == [M] * len(
        parameter_types
    )
    assert [parameter.runtime_value for parameter in parsed.parameters] == [M] * len(
        parameter_types
    )

    assert len(parsed.missing_indexes) == 1
    missing_index = parsed.missing_indexes[0]
    assert missing_index.impact == impact
    assert (missing_index.database, missing_index.schema, missing_index.table) == (
        "db",
        "dbo",
        "T",
    )
    assert missing_index.equality_columns == ("A",)
    assert missing_index.inequality_columns == ("B",)
    assert missing_index.include_columns == ("C",)


_METRIC_ORDER = [
    "total_estimated_cost",
    "statement_count",
    "operator_count",
    "findings_total",
    "critical",
    "high",
    "medium",
    "low",
    "info",
    "missing_index_count",
    "scan_count",
    "key_lookup_count",
    "spill_count",
    "implicit_conversion_count",
    "parameter_count",
    "degree_of_parallelism",
]


def _comparison_report(cost, summary, metrics, degree_of_parallelism):
    return {
        "plan": {
            "source": "generated.sqlplan",
            "total_estimated_cost": cost,
            "metrics": metrics,
            "degree_of_parallelism": degree_of_parallelism,
        },
        "summary": summary,
    }


def _comparison_summary(high, medium):
    return {
        "critical": 0,
        "high": high,
        "medium": medium,
        "low": 0,
        "info": 0,
        "total": high + medium,
    }


def _expected_delta(baseline_cost, candidate_cost):
    if baseline_cost > 0:
        return round(((candidate_cost - baseline_cost) / baseline_cost) * 100.0, 2)
    if candidate_cost == baseline_cost:
        return 0.0
    return 100.0 if candidate_cost > baseline_cost else -100.0


def _expected_verdict(delta, threshold):
    if delta == 0:
        return "unchanged"
    if delta <= -threshold:
        return "improved"
    if delta >= threshold:
        return "regressed"
    return "unchanged"


@settings(max_examples=80, deadline=None)
@example(
    baseline_cost=10,
    candidate_cost=10,
    threshold_pct=0,
)
@given(
    baseline_cost=st.integers(min_value=0, max_value=100_000),
    candidate_cost=st.integers(min_value=0, max_value=100_000),
    threshold_pct=st.sampled_from((0, 0.01, 1, 5, 10, 100)),
)
def test_compare_exact_delta_and_verdict(
    baseline_cost, candidate_cost, threshold_pct
):
    summary = _comparison_summary(0, 0)
    comparison = compare_reports(
        _comparison_report(baseline_cost, summary, {}, 4),
        _comparison_report(candidate_cost, summary.copy(), {}, 4),
        threshold_pct=threshold_pct,
    )

    expected_delta = _expected_delta(baseline_cost, candidate_cost)
    assert comparison.delta_pct == expected_delta
    assert comparison.verdict == _expected_verdict(expected_delta, threshold_pct)
    assert comparison.baseline_cost == float(baseline_cost)
    assert comparison.candidate_cost == float(candidate_cost)
    assert comparison.threshold_pct == threshold_pct


@settings(max_examples=60, deadline=None)
@given(
    baseline_cost=st.integers(min_value=1, max_value=100_000),
    candidate_cost=st.integers(min_value=0, max_value=100_000),
    baseline_high=st.integers(min_value=0, max_value=20),
    candidate_high=st.integers(min_value=0, max_value=20),
    baseline_medium=st.integers(min_value=0, max_value=20),
    candidate_medium=st.integers(min_value=0, max_value=20),
)
def test_compare_exact_changes(
    baseline_cost,
    candidate_cost,
    baseline_high,
    candidate_high,
    baseline_medium,
    candidate_medium,
):
    baseline_summary = _comparison_summary(baseline_high, baseline_medium)
    candidate_summary = _comparison_summary(candidate_high, candidate_medium)
    baseline_metrics = {
        "statement_count": 2,
        "operator_count": 5,
        "missing_index_count": 1,
        "scan_count": 2,
        "key_lookup_count": 1,
        "spill_count": 0,
        "implicit_conversion_count": 1,
        "parameter_count": 2,
    }
    candidate_metrics = {
        "statement_count": 1,
        "operator_count": 3,
        "missing_index_count": 0,
        "scan_count": 1,
        "key_lookup_count": 0,
        "spill_count": 0,
        "implicit_conversion_count": 0,
        "parameter_count": 2,
    }
    comparison = compare_reports(
        _comparison_report(baseline_cost, baseline_summary, baseline_metrics, 4),
        _comparison_report(candidate_cost, candidate_summary, candidate_metrics, 1),
        threshold_pct=5,
    )

    assert comparison.delta_pct == _expected_delta(baseline_cost, candidate_cost)
    assert comparison.verdict == _expected_verdict(
        comparison.delta_pct, comparison.threshold_pct
    )
    assert [change["metric"] for change in comparison.changes] == _METRIC_ORDER
    changes = {change["metric"]: dict(change) for change in comparison.changes}
    assert changes["findings_total"] == {
        "metric": "findings_total",
        "label": "Findings",
        "baseline": baseline_summary["total"],
        "candidate": candidate_summary["total"],
        "delta": candidate_summary["total"] - baseline_summary["total"],
        "direction": (
            "same"
            if candidate_summary["total"] == baseline_summary["total"]
            else (
                "down"
                if candidate_summary["total"] < baseline_summary["total"]
                else "up"
            )
        ),
    }
    assert changes["high"] == {
        "metric": "high",
        "label": "High findings",
        "baseline": baseline_high,
        "candidate": candidate_high,
        "delta": candidate_high - baseline_high,
        "direction": (
            "same"
            if candidate_high == baseline_high
            else ("down" if candidate_high < baseline_high else "up")
        ),
    }
    assert changes["statement_count"] == {
        "metric": "statement_count",
        "label": "Statements",
        "baseline": 2,
        "candidate": 1,
        "delta": -1,
        "direction": "down",
    }
    assert changes["degree_of_parallelism"] == {
        "metric": "degree_of_parallelism",
        "label": "Max DOP",
        "baseline": 4,
        "candidate": 1,
        "delta": -3,
        "direction": "down",
    }
