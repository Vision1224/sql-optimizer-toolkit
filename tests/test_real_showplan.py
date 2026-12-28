"""Regression tests built from the shape real SSMS/SQL Server plans produce.

Every plan here is synthetic and written by hand in the published ShowPlan
namespace (http://schemas.microsoft.com/sqlserver/2004/07/showplan), with
RunTimeInformation counters and the attribute placement that SQL Server emits.
No third-party plan is copied into the repository.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from sql_optimizer_toolkit import __version__
from sql_optimizer_toolkit.parser import parse_plan
from sql_optimizer_toolkit.report import build_report, render
from sql_optimizer_toolkit.rules import RuleConfig, analyze
from sql_optimizer_toolkit.util import REDACTION_MARKER, redact_literals

ROOT = Path(__file__).resolve().parents[1]
NAMESPACE = "http://schemas.microsoft.com/sqlserver/2004/07/showplan"


# --------------------------------------------------------------------------- #
# Synthetic real-format builders
# --------------------------------------------------------------------------- #


def wrap(statements: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-16"?>'
        f'<ShowPlanXML xmlns="{NAMESPACE}" Version="1.564" Build="16.0.1000.6">'
        "<BatchSequence><Batch><Statements>"
        f"{statements}"
        "</Statements></Batch></BatchSequence></ShowPlanXML>"
    )


def runtime(*threads: tuple[int, int], rows_read: tuple[int, ...] = ()) -> str:
    counters = []
    for index, (rows, executions) in enumerate(threads):
        read_attr = f' ActualRowsRead="{rows_read[index]}"' if index < len(rows_read) else ""
        counters.append(
            f'<RunTimeCountersPerThread Thread="{index}" ActualRows="{rows}"'
            f'{read_attr} ActualEndOfScans="{executions}" ActualExecutions="{executions}" />'
        )
    return "<RunTimeInformation>" + "".join(counters) + "</RunTimeInformation>"


def relop(
    *,
    node_id: int = 0,
    physical: str = "Table Scan",
    logical: str = "Table Scan",
    estimated_rows: str = "100",
    cost: str = "1.0",
    rebinds: str = "0",
    extra_attrs: str = "",
    body: str = "",
    children: str = "",
) -> str:
    return (
        f'<RelOp AvgRowSize="32" EstimateCPU="0.1" EstimateIO="0.9"'
        f' EstimateRebinds="{rebinds}" EstimateRewinds="0"'
        f' EstimatedExecutionMode="Row" EstimateRows="{estimated_rows}"'
        f' LogicalOp="{logical}" NodeId="{node_id}" Parallel="false" PhysicalOp="{physical}"'
        f' EstimatedTotalSubtreeCost="{cost}"{extra_attrs}>'
        f'<OutputList />{body}{children}</RelOp>'
    )


def query_plan(relops: str = "", *, extra: str = "") -> str:
    return f'<QueryPlan CachedPlanSize="32" DegreeOfParallelism="1">{extra}{relops}</QueryPlan>'


def statement(
    *,
    statement_id: int = 1,
    text: str = "SELECT 1",
    cost: str = "1.0",
    rows: str = "1",
    options: str = "",
    plan: str = "",
) -> str:
    return (
        f'<StmtSimple StatementCompId="1" StatementEstRows="{rows}" StatementId="{statement_id}"'
        f' StatementOptmLevel="FULL" StatementSubTreeCost="{cost}" StatementText="{text}"'
        f' StatementType="SELECT">{options}{plan}</StmtSimple>'
    )


def analyze_plan(xml: str):
    return analyze(parse_plan(xml.encode("utf-16")))


def codes(xml: str) -> list[str]:
    return [finding.code for finding in analyze_plan(xml).findings]


# --------------------------------------------------------------------------- #
# Defect 1: NoJoinPredicate is an attribute of <Warnings>, not an element
# --------------------------------------------------------------------------- #


def test_no_join_predicate_warning_attribute_is_detected():
    plan = wrap(
        statement(
            plan=query_plan(
                relop(
                    node_id=0,
                    physical="Nested Loops",
                    logical="Inner Join",
                    body='<Warnings NoJoinPredicate="true" /><NestedLoops Optimized="false" />',
                )
            )
        )
    )
    findings = analyze_plan(plan).findings
    finding = next(item for item in findings if item.code == "no-join-predicate")
    assert finding.severity == "critical"
    assert finding.node_id == 0


def test_no_join_predicate_false_attribute_is_not_a_finding():
    plan = wrap(
        statement(
            plan=query_plan(
                relop(
                    node_id=0,
                    physical="Nested Loops",
                    logical="Inner Join",
                    body='<Warnings NoJoinPredicate="false" /><NestedLoops Optimized="false" />',
                )
            )
        )
    )
    assert "no-join-predicate" not in codes(plan)


# --------------------------------------------------------------------------- #
# Defect 2: a key lookup is PhysicalOp="Clustered Index Seek" + Lookup="true"
# --------------------------------------------------------------------------- #


def test_key_lookup_via_indexscan_lookup_attribute_is_detected():
    plan = wrap(
        statement(
            plan=query_plan(
                relop(
                    node_id=0,
                    physical="Clustered Index Seek",
                    logical="Clustered Index Seek",
                    estimated_rows="1",
                    body=(
                        '<IndexScan Lookup="true" Ordered="true">'
                        '<Object Database="[db]" Schema="[dbo]" Table="[T]" Index="[PK_T]" />'
                        "</IndexScan>"
                        + runtime((5000, 5000))
                    ),
                )
            )
        )
    )
    result = analyze_plan(plan)
    finding = next(item for item in result.findings if item.code == "key-lookup-hot")
    assert finding.severity == "medium"
    assert result.metrics["key_lookup_count"] == 1
    # A lookup is not a scan even though its physical operator is a seek.
    assert result.metrics["scan_count"] == 0
    assert not any(item.code == "table-scan-large" for item in result.findings)


# --------------------------------------------------------------------------- #
# Defect 3: EstimateRows is per execution; ActualRows is a total
# --------------------------------------------------------------------------- #


def test_cardinality_does_not_flag_per_execution_matches():
    plan = wrap(
        statement(
            plan=query_plan(
                relop(
                    node_id=1,
                    physical="Index Seek",
                    logical="Index Seek",
                    estimated_rows="1",
                    rebinds="9",
                    body=(
                        '<IndexScan Ordered="true">'
                        '<Object Database="[db]" Schema="[dbo]" Table="[T]" Index="[IX_A]" />'
                        "</IndexScan>"
                        + runtime((5000, 5000))
                    ),
                )
            )
        )
    )
    assert "cardinality-mismatch" not in codes(plan)


def test_cardinality_still_flags_a_real_per_execution_gap():
    plan = wrap(
        statement(
            plan=query_plan(
                relop(
                    node_id=1,
                    physical="Index Seek",
                    logical="Index Seek",
                    estimated_rows="1",
                    body=(
                        '<IndexScan Ordered="true">'
                        '<Object Database="[db]" Schema="[dbo]" Table="[T]" Index="[IX_A]" />'
                        "</IndexScan>"
                        + runtime((5000, 1))
                    ),
                )
            )
        )
    )
    finding = next(item for item in analyze_plan(plan).findings if item.code == "cardinality-mismatch")
    assert finding.severity == "medium"


# --------------------------------------------------------------------------- #
# Defect 4: scalar UDF is a <UserDefinedFunction> inside a ScalarOperator
# --------------------------------------------------------------------------- #


def test_scalar_udf_element_inside_compute_scalar_is_detected():
    scalar = (
        '<ScalarOperator ScalarString="[db].[dbo].[fn]([T].[A])">'
        '<UserDefinedFunction FunctionName="[db].[dbo].[fn]" IsDeterministic="0" />'
        "</ScalarOperator>"
    )
    compute = (
        "<ComputeScalar><DefinedValues><DefinedValue>"
        f"{scalar}"
        "</DefinedValue></DefinedValues></ComputeScalar>"
    )
    plan = wrap(
        statement(
            plan=query_plan(
                relop(
                    node_id=0,
                    physical="Compute Scalar",
                    logical="Compute Scalar",
                    body=compute,
                )
            )
        )
    )
    finding = next(item for item in analyze_plan(plan).findings if item.code == "scalar-udf")
    assert finding.severity == "medium"


# --------------------------------------------------------------------------- #
# Defect 5: pushed-down predicates make EstimateRows small but rows read large
# --------------------------------------------------------------------------- #


def _scan_plan(*attrs: str, body: str = "") -> str:
    extra = "".join(f" {attr}" for attr in attrs)
    return wrap(
        statement(
            plan=query_plan(
                relop(
                    node_id=1,
                    physical="Table Scan",
                    logical="Table Scan",
                    estimated_rows="100",
                    extra_attrs=extra,
                    body=(
                        '<TableScan Ordered="false">'
                        '<Object Database="[db]" Schema="[dbo]" Table="[T]" />'
                        "</TableScan>" + body
                    ),
                )
            )
        )
    )


def test_table_scan_large_uses_estimated_rows_read():
    plan = _scan_plan('EstimatedRowsRead="2000000"', 'TableCardinality="2000000"')
    finding = next(item for item in analyze_plan(plan).findings if item.code == "table-scan-large")
    assert finding.severity == "high"


def test_table_scan_large_falls_back_to_table_cardinality():
    plan = _scan_plan('TableCardinality="2000000"')
    assert "table-scan-large" in codes(plan)


def test_table_scan_large_uses_actual_rows_read():
    plan = _scan_plan(
        'EstimatedRowsRead="100"',
        'TableCardinality="100"',
        body=runtime((10, 1), rows_read=(2_000_000,)),
    )
    assert "table-scan-large" in codes(plan)


# --------------------------------------------------------------------------- #
# Defect 6: literals and parameter values must not reach any report
# --------------------------------------------------------------------------- #

_SECRET = "sk_live_TOKEN"
_SECRET_COUNTRY = "SecretCountry"
_SECRET_PLAN = wrap(
    statement(
        text=(
            "SELECT * FROM dbo.Users WHERE ApiKey = 'sk_live_TOKEN'"
            " AND Country = N'SecretCountry'"
        ),
        plan=query_plan(
            extra=(
                "<ParameterList>"
                '<ColumnReference Column="@key" ParameterDataType="varchar(64)"'
                " ParameterCompiledValue=\"'sk_live_TOKEN'\""
                " ParameterRuntimeValue=\"'sk_live_TOKEN'\" />"
                "</ParameterList>"
            ),
            relops=relop(
                node_id=1,
                physical="Index Scan",
                logical="Index Scan",
                body=(
                    '<Warnings><PlanAffectingConvert ConvertIssue="Seek Plan"'
                    " Expression=\"[db].[dbo].[Users].[ApiKey]=('sk_live_TOKEN')\" />"
                    "</Warnings>"
                    '<IndexScan Ordered="false">'
                    '<Object Database="[db]" Schema="[dbo]" Table="[Users]" Index="[IX_ApiKey]" />'
                    '<Predicate><ScalarOperator ScalarString="'
                    "[db].[dbo].[Users].[ApiKey]=('sk_live_TOKEN')\" />"
                    "</Predicate></IndexScan>"
                ),
            ),
        ),
    )
)


def _report(xml: str, *, redact: bool = True):
    parsed = parse_plan(xml.encode("utf-16"), redact_literals=redact)
    return build_report(parsed, analyze(parsed), tool_version=__version__, top=10)


def test_literals_are_redacted_in_every_format_by_default():
    report = _report(_SECRET_PLAN)
    for output_format in ("text", "json", "markdown"):
        rendered = render(report, output_format)
        assert _SECRET not in rendered
        assert _SECRET_COUNTRY not in rendered
        assert REDACTION_MARKER in rendered
    assert report["parameters"][0]["compiled_value"] == REDACTION_MARKER
    assert report["parameters"][0]["runtime_value"] == REDACTION_MARKER


def test_show_literals_opt_in_keeps_the_values():
    report = _report(_SECRET_PLAN, redact=False)
    assert _SECRET in render(report, "text")
    assert _SECRET in render(report, "json")
    assert _SECRET in render(report, "markdown")


def test_comment_markers_inside_string_literals_do_not_start_comments():
    text = "SELECT '/* keep */', /* LEAK */ x -- LEAK2\n"
    assert redact_literals(text) == (
        f"SELECT {REDACTION_MARKER}, {REDACTION_MARKER} x {REDACTION_MARKER}\n"
    )


def test_nested_block_comments_are_fully_redacted():
    assert redact_literals("a /* L1 /* L2 */ L3 */ b") == f"a {REDACTION_MARKER} b"
    plan = wrap(
        statement(text="SELECT 1 /* outer LEAKOUT /* inner LEAKIN */ tail LEAKTAIL */ AS N")
    )
    report = _report(plan)
    rendered = render(report, "json")
    for leak in ("LEAKOUT", "LEAKIN", "LEAKTAIL"):
        assert leak not in rendered
    assert REDACTION_MARKER in rendered


def _comment_plan() -> str:
    scalar = (
        "CONVERT_IMPLICIT(nvarchar(50),[dbo].[C].[Name],0)=c.Name "
        "/* LEAKSBLOCK */ AND 1=1 -- LEAKSLINE&#10;"
    )
    body = (
        '<IndexScan Ordered="false">'
        '<Object Database="[db]" Schema="[dbo]" Table="[C]" />'
        f'<Predicate><ScalarOperator ScalarString="{scalar}" /></Predicate>'
        "</IndexScan>"
    )
    return wrap(
        statement(
            text=(
                "SELECT c.Name FROM dbo.C c WHERE c.Name = 'x' /* LEAKBLOCK */ "
                "AND c.Note = N'y' -- LEAKCMT&#10;"
            ),
            plan=query_plan(
                relops=relop(
                    node_id=0,
                    physical="Clustered Index Scan",
                    logical="Clustered Index Scan",
                    estimated_rows="1000",
                    body=body,
                )
            ),
        )
    )


def test_comments_are_redacted_in_statement_text_and_scalar_expressions():
    report = _report(_comment_plan())
    for output_format in ("text", "json"):
        rendered = render(report, output_format)
        for leak in ("LEAKBLOCK", "LEAKCMT", "LEAKSBLOCK", "LEAKSLINE"):
            assert leak not in rendered
        assert REDACTION_MARKER in rendered
    markdown = render(report, "markdown")
    for leak in ("LEAKSBLOCK", "LEAKSLINE"):
        assert leak not in markdown
    assert REDACTION_MARKER in markdown


def test_show_literals_opt_in_keeps_comments():
    report = _report(_comment_plan(), redact=False)
    assert "LEAKBLOCK" in render(report, "text")
    assert "LEAKSLINE" in render(report, "markdown")


def test_quoted_identifier_false_redacts_double_quoted_values():
    assert redact_literals('SELECT "LEAKDQ"', quoted_identifier=False) == (
        f"SELECT {REDACTION_MARKER}"
    )
    scalar = 'CONVERT_IMPLICIT(nvarchar(50),[dbo].[C].[Name],0)=&quot;LEAKDQ&quot;'
    plan = wrap(
        statement(
            text="SELECT &quot;LEAKDQ&quot; AS v FROM dbo.C",
            options='<StatementSetOptions ANSI_NULLS="true" QUOTED_IDENTIFIER="false" />',
            plan=query_plan(
                relops=relop(
                    node_id=0,
                    physical="Clustered Index Scan",
                    logical="Clustered Index Scan",
                    body=(
                        '<IndexScan Ordered="false">'
                        '<Object Database="[db]" Schema="[dbo]" Table="[C]" />'
                        f'<Predicate><ScalarOperator ScalarString="{scalar}" /></Predicate>'
                        "</IndexScan>"
                    ),
                )
            ),
        )
    )
    report = _report(plan)
    for output_format in ("text", "json", "markdown"):
        rendered = render(report, output_format)
        assert "LEAKDQ" not in rendered
        assert REDACTION_MARKER in rendered
    assert "LEAKDQ" in render(_report(plan, redact=False), "text")


def test_quoted_identifier_true_or_absent_keeps_double_quoted_identifiers():
    for options in ("", '<StatementSetOptions QUOTED_IDENTIFIER="true" />'):
        plan = wrap(
            statement(
                text="SELECT &quot;SomeColumn&quot;, &apos;x&apos; FROM dbo.C",
                options=options,
            )
        )
        text = _report(plan)["statements"][0]["text"]
        assert '"SomeColumn"' in text
        assert "'x'" not in text
        assert REDACTION_MARKER in text


_NUMERIC_LEAKS = (
    "123456789",
    "4111111111111111",
    "0xDEADBEEFCAFE1234",
    "987654321",
    "1.25",
    "1e10",
)


def _numeric_plan() -> str:
    scalar = "CONVERT_IMPLICIT(nvarchar(50),[dbo].[C].[Ssn],0)=987654321"
    return wrap(
        statement(
            text=(
                "SELECT c.Name FROM dbo.C c WHERE c.Ssn = 123456789 "
                "AND c.Card = 4111111111111111 AND c.Tok = 0xDEADBEEFCAFE1234 "
                "AND c.Rate = 1.25 AND c.Sci = 1e10"
            ),
            plan=query_plan(
                relops=relop(
                    node_id=0,
                    physical="Clustered Index Scan",
                    logical="Clustered Index Scan",
                    body=(
                        '<IndexScan Ordered="false">'
                        '<Object Database="[db]" Schema="[dbo]" Table="[C]" />'
                        f'<Predicate><ScalarOperator ScalarString="{scalar}" /></Predicate>'
                        "</IndexScan>"
                    ),
                )
            ),
        )
    )


def test_numeric_literals_are_redacted_without_touching_identifiers():
    text = "SELECT col1, @p1, [Col2], 123, 4.5, 0xAB FROM dbo.T3 WHERE x = 6"
    assert redact_literals(text, redact_numbers=True) == (
        "SELECT col1, @p1, [Col2], [redacted], [redacted], [redacted] "
        "FROM dbo.T3 WHERE x = [redacted]"
    )
    assert redact_literals("SELECT 1", redact_numbers=False) == "SELECT 1"


def test_money_literals_are_redacted_in_full():
    text = (
        "SELECT c.Name FROM dbo.C c WHERE c.Amt = $1234.56 "
        "AND c.Amt2 = -$99.10 AND c.Amt3 = +$5.00 "
        "AND c.Eur = €1,234.56 AND c.Gbp = £1.234,56 AND c.Int = $42"
    )
    scalar = "CONVERT_IMPLICIT(money,[dbo].[C].[Amt],0)=$1234.56"
    plan = wrap(
        statement(
            text=text,
            plan=query_plan(
                relops=relop(
                    body=(
                        '<IndexScan Ordered="false">'
                        '<Object Database="[db]" Schema="[dbo]" Table="[C]" />'
                        f'<Predicate><ScalarOperator ScalarString="{scalar}" /></Predicate>'
                        "</IndexScan>"
                    )
                )
            ),
        )
    )
    assert redact_literals("WHERE a = $1234.56 AND b = -$99.10") == (
        f"WHERE a = {REDACTION_MARKER} AND b = {REDACTION_MARKER}"
    )
    assert redact_literals("€1,234.56 £1.234,56 $42") == (
        f"{REDACTION_MARKER} {REDACTION_MARKER} {REDACTION_MARKER}"
    )
    assert redact_literals("WHERE a = $1234.56", redact_numbers=False) == (
        "WHERE a = $1234.56"
    )

    report = _report(plan)
    for output_format in ("text", "json"):
        rendered = render(report, output_format)
        for leak in ("$1234", "1234.56", "-$99", "$99", "+$5", "€", "£", "$42"):
            assert leak not in rendered
        assert REDACTION_MARKER in rendered
    markdown = render(report, "markdown")
    assert "$1234" not in markdown
    assert REDACTION_MARKER in markdown
    shown = _report(plan, redact=False)
    for expected in ("$1234.56", "-$99.10", "+$5.00", "€1,234.56", "£1.234,56", "$42"):
        assert expected in render(shown, "text")


def test_numeric_literals_are_redacted_in_reports():
    report = _report(_numeric_plan())
    for output_format in ("text", "json"):
        rendered = render(report, output_format)
        for leak in _NUMERIC_LEAKS:
            assert leak not in rendered
        assert REDACTION_MARKER in rendered
    assert "987654321" not in render(report, "markdown")
    shown = _report(_numeric_plan(), redact=False)
    for leak in _NUMERIC_LEAKS:
        assert leak in render(shown, "text")


def test_numeric_redaction_preserves_identifiers_and_plan_attributes():
    plan = wrap(
        statement(
            text=(
                "SELECT [Col1], &quot;Quoted1&quot;, col2, @p1 "
                "FROM dbo.Table3 WHERE col4 = 42"
            ),
            plan=query_plan(relops=relop(node_id=7, estimated_rows="1000")),
        )
    )
    report = _report(plan)
    text = report["statements"][0]["text"]
    for keep in ("[Col1]", '"Quoted1"', "col2", "@p1", "Table3", "col4"):
        assert keep in text
    assert "42" not in text
    assert REDACTION_MARKER in text
    assert report["operators"][0]["node_id"] == 7
    assert report["operators"][0]["estimated_rows"] == 1000.0


def test_hex_password_hash_is_redacted():
    report = _report(
        wrap(statement(text="CREATE LOGIN b WITH PASSWORD = 0x0200A1B2C3D4E5F6 HASHED"))
    )
    for output_format in ("text", "json"):
        rendered = render(report, output_format)
        assert "0x0200A1B2C3D4E5F6" not in rendered
        assert REDACTION_MARKER in rendered


def test_unclosed_bracket_redacts_following_literals():
    report = _report(
        wrap(statement(text="SELECT 1 FROM dbo.C WHERE [c.Odd = 'SECRET' AND c.X = 42 -- LEAKBR"))
    )
    for output_format in ("text", "json"):
        rendered = render(report, output_format)
        for leak in ("SECRET", "42", "LEAKBR"):
            assert leak not in rendered
        assert REDACTION_MARKER in rendered


def test_unclosed_double_quote_redacts_following_literals():
    report = _report(
        wrap(
            statement(
                text=(
                    "SELECT 1 FROM dbo.C WHERE &quot;c.Odd = 'SECRETQ' "
                    "AND c.X = 43 -- LEAKQT"
                )
            )
        )
    )
    for output_format in ("text", "json"):
        rendered = render(report, output_format)
        for leak in ("SECRETQ", "43", "LEAKQT"):
            assert leak not in rendered
        assert REDACTION_MARKER in rendered


def test_non_finite_estimate_rows_keeps_json_valid():
    for raw in ("NaN", "Infinity", "-Infinity"):
        plan = wrap(
            statement(
                plan=query_plan(
                    relops=relop(node_id=0, estimated_rows=raw, cost="Infinity")
                )
            )
        )
        payload = json.loads(render(_report(plan), "json"))
        assert payload["operators"][0]["estimated_rows"] is None
        assert payload["operators"][0]["estimated_subtree_cost"] is None


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "sql_optimizer_toolkit", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_cli_redacts_by_default_and_show_literals_opts_out(tmp_path):
    plan = tmp_path / "secret.sqlplan"
    plan.write_bytes(_SECRET_PLAN.encode("utf-16"))
    redacted = _run_cli("analyze", str(plan), "--format", "json")
    assert redacted.returncode == 0
    assert _SECRET not in redacted.stdout
    assert _SECRET_COUNTRY not in redacted.stdout
    shown = _run_cli("analyze", str(plan), "--format", "json", "--show-literals")
    assert shown.returncode == 0
    assert _SECRET in shown.stdout


def test_cli_redacts_comments_and_show_literals_keeps_them(tmp_path):
    plan = tmp_path / "comments.sqlplan"
    plan.write_bytes(
        wrap(statement(text="SELECT 1 /* LEAKBLOCK */ -- LEAKCMT&#10;")).encode("utf-16")
    )
    redacted = _run_cli("analyze", str(plan), "--format", "json")
    assert redacted.returncode == 0
    assert "LEAKBLOCK" not in redacted.stdout
    assert "LEAKCMT" not in redacted.stdout
    shown = _run_cli("analyze", str(plan), "--format", "json", "--show-literals")
    assert shown.returncode == 0
    assert "LEAKBLOCK" in shown.stdout
    assert "LEAKCMT" in shown.stdout


def test_numeric_literals_are_redacted_in_utf16_and_utf8_files(tmp_path):
    for encoding in ("utf-16", "utf-8"):
        xml = _numeric_plan()
        if encoding == "utf-8":
            xml = xml.replace('encoding="utf-16"', 'encoding="utf-8"', 1)
        payload = xml.encode(encoding)
        if encoding == "utf-16":
            assert payload.startswith(b"\xff\xfe")
        path = tmp_path / f"numeric-{encoding}.sqlplan"
        path.write_bytes(payload)
        result = _run_cli("analyze", str(path), "--format", "json")
        assert result.returncode == 0, result.stderr
        for leak in _NUMERIC_LEAKS:
            assert leak not in result.stdout
        assert REDACTION_MARKER in result.stdout


def test_cli_json_survives_non_finite_numeric_attributes(tmp_path):
    plan = wrap(
        statement(
            plan=query_plan(relops=relop(node_id=0, estimated_rows="NaN", cost="Infinity"))
        )
    )
    path = tmp_path / "nan.sqlplan"
    path.write_bytes(plan.encode("utf-16"))
    result = _run_cli("analyze", str(path), "--format", "json")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["operators"][0]["estimated_rows"] is None
    assert payload["operators"][0]["estimated_subtree_cost"] is None


def test_demo_output_never_contains_bundled_literals():
    for output_format in ("text", "json", "markdown"):
        demo = _run_cli("demo", "--format", output_format)
        assert demo.returncode == 0
        assert "synthetic-user" not in demo.stdout


# --------------------------------------------------------------------------- #
# UTF-16 with BOM, as written by SSMS "Save plan" and Profiler
# --------------------------------------------------------------------------- #


def test_utf16_bom_file_parses(tmp_path):
    plan = tmp_path / "utf16.sqlplan"
    plan.write_bytes(_SECRET_PLAN.encode("utf-16"))
    assert plan.read_bytes().startswith(b"\xff\xfe")
    parsed = parse_plan(plan, redact_literals=False)
    assert parsed.statements[0].statement_id == 1
    assert parsed.operators
    assert _SECRET in parsed.statements[0].text


# --------------------------------------------------------------------------- #
# Same mistake elsewhere: warnings and statement containers
# --------------------------------------------------------------------------- #


def test_utf8_bom_with_mislabeled_utf16_declaration_parses(tmp_path):
    plan = tmp_path / "mislabeled.sqlplan"
    plan.write_bytes(b"\xef\xbb\xbf" + _SECRET_PLAN.encode("utf-8"))
    parsed = parse_plan(plan, redact_literals=False)
    assert parsed.statements[0].statement_id == 1
    assert parsed.operators


def test_unmatched_indexes_queryplan_element_is_detected():
    plan = wrap(
        statement(
            plan=query_plan(
                extra=(
                    "<UnmatchedIndexes><Parameterization>"
                    '<Object Database="[db]" Schema="[dbo]" Table="[T]" Index="[IX_Filtered]" />'
                    "</Parameterization></UnmatchedIndexes>"
                ),
                relops=relop(node_id=0),
            )
        )
    )
    finding = next(item for item in analyze_plan(plan).findings if item.code == "unmatched-index")
    assert finding.severity == "medium"


def test_spill_and_memory_grant_warnings_in_real_placement():
    plan = wrap(
        statement(
            plan=query_plan(
                extra=(
                    "<Warnings>"
                    '<MemoryGrantWarning GrantWarningKind="Excessive Grant" RequestedMemory="1024"'
                    ' GrantedMemory="2048" MaxUsedMemory="512" />'
                    "</Warnings>"
                ),
                relops=relop(
                    node_id=0,
                    physical="Sort",
                    logical="Sort",
                    body=(
                        "<RunTimeInformation>"
                        '<RunTimeCountersPerThread Thread="0" ActualRows="10" ActualExecutions="1"'
                        ' ActualEndOfScans="1" />'
                        "</RunTimeInformation>"
                        "<Warnings>"
                        '<SpillToTempDb SpillLevel="1" SpilledThreadCount="2" />'
                        '<SortSpillDetails GrantedMemoryKb="1024" UsedMemoryKb="2048"'
                        ' WritesToTempDb="3" />'
                        "</Warnings>"
                    ),
                ),
            )
        )
    )
    found = codes(plan)
    assert "tempdb-spill" in found
    assert "memory-grant-warning" in found


def test_parallel_single_execution_per_thread_matches_total_estimate():
    plan = wrap(
        statement(
            plan=query_plan(
                relops=relop(
                    node_id=0,
                    physical="Sort",
                    logical="Sort",
                    estimated_rows="130",
                    body=runtime(*((12, 1) for _ in range(8))),
                )
            )
        )
    )
    operator = parse_plan(plan.encode("utf-16")).operators[0]
    assert operator.actual_rows == 96
    assert operator.actual_executions == 8
    assert operator.max_executions == 1
    assert "cardinality-mismatch" not in codes(plan)


def test_parallel_many_executions_divides_by_total_executions():
    plan = wrap(
        statement(
            plan=query_plan(
                relops=relop(
                    node_id=0,
                    physical="Sort",
                    logical="Sort",
                    estimated_rows="2",
                    body=runtime(*((2000, 1000) for _ in range(16))),
                )
            )
        )
    )
    operator = parse_plan(plan.encode("utf-16")).operators[0]
    assert operator.actual_rows == 32000
    assert operator.actual_executions == 16000
    assert operator.max_executions == 1000
    assert "cardinality-mismatch" not in codes(plan)


def test_nested_real_children_do_not_make_a_join_a_leaf():
    scan = '<IndexScan Ordered="false">' + (
        '<Object Database="[db]" Schema="[dbo]" Table="[T]" Index="[IX]" />'
    ) + "</IndexScan>"

    def child(node_id: int) -> str:
        return relop(
            node_id=node_id,
            physical="Index Scan",
            logical="Index Scan",
            estimated_rows="1000",
            body=runtime((10000, 1)) + scan,
        )

    plan = wrap(
        statement(
            plan=query_plan(
                relops=relop(
                    node_id=0,
                    physical="Nested Loops",
                    logical="Inner Join",
                    estimated_rows="10",
                    body=(
                        runtime((10000, 1))
                        + '<NestedLoops Optimized="false">'
                        + child(1)
                        + child(2)
                        + "</NestedLoops>"
                    ),
                )
            )
        )
    )
    parsed = parse_plan(plan.encode("utf-16"))
    by_id = {operator.node_id: operator for operator in parsed.operators}
    assert by_id[0].child_count == 2
    mismatches = {
        finding.node_id
        for finding in analyze(parsed).findings
        if finding.code == "cardinality-mismatch"
    }
    assert mismatches == {1, 2}


def test_columns_without_statistics_does_not_become_columnreference_warnings():
    plan = wrap(
        statement(
            plan=query_plan(
                relops=relop(
                    node_id=0,
                    body=(
                        "<Warnings><ColumnsWithNoStatistics>"
                        '<ColumnReference Database="[db]" Schema="[dbo]" Table="[T]"'
                        ' Column="[A]" />'
                        "</ColumnsWithNoStatistics></Warnings>"
                    ),
                )
            )
        )
    )
    parsed = parse_plan(plan.encode("utf-16"))
    kinds = [warning.kind for warning in parsed.warnings]
    assert "ColumnsWithNoStatistics" in kinds
    assert "ColumnReference" not in kinds


def test_parallel_plan_sums_threads_for_key_lookup_threshold():
    plan = wrap(
        statement(
            plan=query_plan(
                relops=relop(
                    node_id=0,
                    physical="Clustered Index Seek",
                    logical="Clustered Index Seek",
                    estimated_rows="1",
                    body=(
                        '<IndexScan Lookup="true" Ordered="true">'
                        '<Object Database="[db]" Schema="[dbo]" Table="[T]" Index="[PK_T]" />'
                        "</IndexScan>" + runtime((1000, 1000), (4000, 4000))
                    ),
                )
            )
        )
    )
    parsed = parse_plan(plan.encode("utf-16"))
    operator = parsed.operators[0]
    assert operator.actual_rows == 5000
    assert operator.actual_executions == 5000
    assert "key-lookup-hot" in codes(plan)


def test_stmt_cursor_plan_is_analyzed():
    plan = wrap(
        '<StmtCursor StatementId="1" StatementText="DECLARE c CURSOR FOR SELECT * FROM dbo.T"'
        ' StatementType="DECLARE CURSOR" StatementSubTreeCost="5.0">'
        "<CursorPlan><Operation OperationType=\"PopulateQuery\">"
        + query_plan(
            relop(
                node_id=1,
                physical="Table Scan",
                logical="Table Scan",
                estimated_rows="100",
                extra_attrs=' EstimatedRowsRead="2000000" TableCardinality="2000000"',
                body=(
                    '<TableScan Ordered="false">'
                    '<Object Database="[db]" Schema="[dbo]" Table="[T]" />'
                    "</TableScan>"
                ),
            )
        )
        + "</Operation></CursorPlan></StmtCursor>"
    )
    parsed = parse_plan(plan.encode("utf-16"))
    assert [item.statement_id for item in parsed.statements] == [1]
    result = analyze(parsed)
    assert "table-scan-large" in {finding.code for finding in result.findings}


def test_stmt_cond_condition_plan_is_analyzed():
    plan = wrap(
        '<StmtCond StatementId="1" StatementText="IF EXISTS (SELECT 1 FROM dbo.T)"'
        ' StatementType="IF">'
        "<Condition>"
        + query_plan(
            relop(
                node_id=1,
                physical="Table Scan",
                logical="Table Scan",
                estimated_rows="100",
                extra_attrs=' EstimatedRowsRead="2000000" TableCardinality="2000000"',
                body=(
                    '<TableScan Ordered="false">'
                    '<Object Database="[db]" Schema="[dbo]" Table="[T]" />'
                    "</TableScan>"
                ),
            )
        )
        + "</Condition>"
        "<Then><Statements>"
        + statement(statement_id=2, plan=query_plan(relop(node_id=1)))
        + "</Statements></Then></StmtCond>"
    )
    parsed = parse_plan(plan.encode("utf-16"))
    assert {item.statement_id for item in parsed.statements} == {1, 2}
    result = analyze(parsed)
    assert any(
        finding.code == "table-scan-large" and finding.statement_id == 1
        for finding in result.findings
    )


def test_compare_works_across_real_format_plans():
    from sql_optimizer_toolkit.compare import compare_reports

    before = wrap(
        statement(
            cost="10.0",
            plan=query_plan(
                relop(
                    node_id=1,
                    physical="Table Scan",
                    logical="Table Scan",
                    estimated_rows="100",
                    cost="10.0",
                    extra_attrs=' EstimatedRowsRead="2000000"',
                    body=(
                        '<TableScan Ordered="false">'
                        '<Object Database="[db]" Schema="[dbo]" Table="[T]" />'
                        "</TableScan>"
                    ),
                )
            ),
        )
    )
    after = wrap(
        statement(
            cost="1.0",
            plan=query_plan(
                relop(
                    node_id=1,
                    physical="Index Seek",
                    logical="Index Seek",
                    estimated_rows="100",
                    cost="1.0",
                    body=(
                        '<IndexScan Ordered="true">'
                        '<Object Database="[db]" Schema="[dbo]" Table="[T]" Index="[IX_A]" />'
                        "</IndexScan>"
                    ),
                )
            ),
        )
    )
    comparison = compare_reports(_report(before), _report(after))
    assert comparison.verdict == "improved"


def test_configurable_scan_threshold_still_applies_to_rows_read():
    plan = _scan_plan('EstimatedRowsRead="2000000"')
    parsed = parse_plan(plan.encode("utf-16"))
    result = analyze(parsed, RuleConfig(large_scan_rows=10_000_000))
    assert not any(item.code == "table-scan-large" for item in result.findings)


def test_json_report_records_that_literals_were_redacted():
    payload = json.loads(render(_report(_SECRET_PLAN), "json"))
    assert payload["plan"]["literals_redacted"] is True
