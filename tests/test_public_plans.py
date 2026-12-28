from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "public_plans"
HASHES = {
    "mssamples_compare1_slow.sqlplan": "b8ed821528d705cb7502d00e2588a280c35f97b83361531346aa56ff281c2c12",
    "mssamples_compare1_fast.sqlplan": "224007b3c2ba893c64c749d3b8d7b50b7f96f43b5224667e6835e9ac99747bc8",
    "perfstudio_isnull.sqlplan": "0d085a4a50e77af102ce1e8b5c5500255111f25aea1613097d23caae3ca52438",
    "perfstudio_non_sargable_function.sqlplan": "0634e07db8ee9565a2ae4c4d8b5a63c7a4f335ac045f1b8b34bdd52e1301258e",
    "perfstudio_local_variable.sqlplan": "8b62b5c79f54c0ba349f113b8feb576fd5916b5fc870d0a7bb93820ac887630a",
}
PUBLIC_DATABASES = {"AdventureWorks2014", "StackOverflow2013"}
SENSITIVE_ATTRIBUTES = {
    "server", "servername", "machine", "machinename", "host", "hostname",
    "login", "loginname", "username",
}
LITERAL_FIELDS = {"statementtext", "scalarstring", "scalaroperator"}
PARAMETER_FIELDS = {"parametercompiledvalue", "parameterruntimevalue"}
SQL_STRING = re.compile(r"N?'(?:''|[^'])*'", re.IGNORECASE)
SQL_NUMBER = re.compile(r"(?<![\w@#$])(?:0[xX][\da-fA-F]+|\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+)(?![\w@#$])")


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "sql_optimizer_toolkit", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def plan_root(path: Path) -> ET.Element:
    text = path.read_bytes().decode("utf-8-sig")
    text = text.replace('encoding="utf-16"', 'encoding="utf-8"', 1)
    return ET.fromstring(text)


def fixture_literals(path: Path) -> tuple[set[str], set[str]]:
    values: set[str] = set()
    numbers: set[str] = set()
    for element in plan_root(path).iter():
        for name, value in element.attrib.items():
            field = name.rsplit("}", 1)[-1].lower()
            if field in LITERAL_FIELDS:
                for match in SQL_STRING.finditer(value):
                    token = match.group(0)
                    values.add(token)
                    values.add(token.lstrip("Nn")[1:-1].replace("''", "'"))
                numbers.update(SQL_NUMBER.findall(value))
            elif field in PARAMETER_FIELDS and value:
                values.add(value)
    values.discard("")
    return values, numbers


@pytest.mark.parametrize("name,expected", HASHES.items())
def test_public_plan_fixture_hash_is_unchanged(name: str, expected: str):
    assert hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest() == expected


@pytest.mark.parametrize("name", HASHES)
def test_public_plan_has_no_machine_or_login_attributes(name: str):
    root = plan_root(FIXTURES / name)
    attributes = {key.rsplit("}", 1)[-1].lower() for node in root.iter() for key in node.attrib}
    assert not attributes.intersection(SENSITIVE_ATTRIBUTES)
    databases = {
        value.strip("[]")
        for node in root.iter()
        for key, value in node.attrib.items()
        if key.rsplit("}", 1)[-1].lower() == "database"
    }
    assert databases
    assert databases <= PUBLIC_DATABASES


def sql_texts_from_output(output: str) -> list[str]:
    sql_texts: list[str] = []
    try:
        payload = json.loads(output)
    except json.JSONDecodeError:
        payload = None

    def collect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key.lower() == "detail" and isinstance(item, str):
                    expression = re.search(r"Expression:\s*(.*)", item, re.IGNORECASE)
                    if expression:
                        sql_texts.append(expression.group(1))
                elif key.lower() in {"text", "expression", "expressions"}:
                    if isinstance(item, str):
                        sql_texts.append(item)
                    elif isinstance(item, list):
                        sql_texts.extend(str(entry) for entry in item)
                else:
                    collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    if payload is not None:
        collect(payload)
    else:
        lines = output.splitlines()
        in_sql_block = False
        for line in lines:
            if line.strip() == "```sql":
                in_sql_block = True
                continue
            if in_sql_block:
                if line.strip() == "```":
                    in_sql_block = False
                else:
                    sql_texts.append(line)
            elif match := re.search(r"Expression:\s*(.*)", line, re.IGNORECASE):
                sql_texts.append(match.group(1))
            elif match := re.match(r"\s*- \*\*[^*]+\*\*:\s*(.*)", line):
                # Markdown has no statement block; its rendered SQL is only
                # the finding detail's Expression value after this prefix.
                expression = re.search(r"Expression:\s*(.*)", match.group(1), re.IGNORECASE)
                if expression:
                    sql_texts.append(expression.group(1))
            elif match := re.match(r"^\s*\[\d+\]\s+(SELECT\b.*)", line, re.IGNORECASE):
                if " cost=" not in match.group(1):
                    sql_texts.append(match.group(1))
            elif re.match(r"^\s+SELECT\b", line, re.IGNORECASE):
                sql_texts.append(line.strip())
    return sql_texts


def leaked_numeric_literals(output: str, numbers: set[str]) -> set[str]:
    sql_texts = sql_texts_from_output(output)
    return {
        number
        for number in numbers
        if any(re.search(rf"(?<![\w@#$\[]) {re.escape(number)} (?![\w@#$\]])", text, re.VERBOSE) for text in sql_texts)
    }


def assert_literals_hidden(output: str, literals: set[str], numbers: set[str]):
    assert literals or numbers, "fixture literal extractor returned an empty set"
    leaks = {literal for literal in literals if literal and literal in output}
    assert not leaks, f"literal values leaked: {sorted(leaks)!r}"
    # Numeric plan literals can coincide with report metrics (for example 0,
    # statement IDs, or database names). Check their SQL expression positions.
    leaks = leaked_numeric_literals(output, numbers)
    assert not leaks, f"numeric literals leaked in SQL text: {sorted(leaks)!r}"


def assert_analyze_format(output: str, output_format: str):
    if output_format == "text":
        lines = output.splitlines()
        assert lines[0].startswith("SQL Optimizer Toolkit ")
        assert lines[1] and set(lines[1]) == {"="}
    elif output_format == "markdown":
        assert output.startswith("# SQL Optimizer Toolkit ")
        assert "| Metric | Value |" in output
    else:
        payload = json.loads(output)
        assert payload["schema"] == "sqlopt.report/v1"


@pytest.mark.parametrize("name", HASHES)
@pytest.mark.parametrize("output_format", ["text", "json", "markdown"])
def test_analyze_public_plan_formats_parse_and_redact(name: str, output_format: str):
    path = FIXTURES / name
    literals, numbers = fixture_literals(path)
    result = run_cli("analyze", str(path), "--format", output_format)
    assert result.returncode == 0, result.stderr
    assert_analyze_format(result.stdout, output_format)
    assert_literals_hidden(result.stdout, literals, numbers)
    if output_format == "json":
        payload = json.loads(result.stdout)
        assert payload["statements"]
        assert payload["operators"]


@pytest.mark.parametrize("output_format", ["text", "json", "markdown"])
def test_compare_public_plans_formats_and_redacts(output_format: str):
    slow = FIXTURES / "mssamples_compare1_slow.sqlplan"
    fast = FIXTURES / "mssamples_compare1_fast.sqlplan"
    slow_literals, slow_numbers = fixture_literals(slow)
    fast_literals, fast_numbers = fixture_literals(fast)
    literals = slow_literals | fast_literals
    result = run_cli("compare", str(slow), str(fast), "--format", output_format)
    assert result.returncode == 0, result.stderr
    if output_format == "json":
        comparison = json.loads(result.stdout)
        assert comparison["verdict"] == "improved"
        assert comparison["candidate_cost"] < comparison["baseline_cost"]
        assert comparison["candidate_metrics"]["operator_count"] < comparison["baseline_metrics"]["operator_count"]
    else:
        assert "IMPROVED" in result.stdout
        costs = re.search(r"Estimated cost\s+([\d.]+)\s+->\s+([\d.]+)", result.stdout)
        operators = re.search(r"Operators\s+(\d+)\s+->\s+(\d+)", result.stdout)
        if output_format == "markdown":
            costs = re.search(r"\| Cost \| ([\d.]+) \| ([\d.]+) \|", result.stdout)
            operators = re.search(r"\| Operators \| (\d+) \| (\d+) \|", result.stdout)
        assert costs and float(costs.group(2)) < float(costs.group(1))
        assert operators and int(operators.group(2)) < int(operators.group(1))
    # Comparison output contains summaries and metrics only. Keep this literal
    # scan as a guard; the verdict, cost, and operator assertions above verify behavior.
    assert_literals_hidden(result.stdout, literals, slow_numbers | fast_numbers)
    if output_format == "markdown":
        assert "Baseline" in result.stdout
        assert "Candidate" in result.stdout
    else:
        assert "mssamples_compare1_slow.sqlplan" in result.stdout
        assert "mssamples_compare1_fast.sqlplan" in result.stdout


def test_show_literals_positive_control_exposes_fixture_literal():
    path = FIXTURES / "perfstudio_isnull.sqlplan"
    literals, _ = fixture_literals(path)
    assert literals, "fixture literal extractor returned an empty set"
    result = run_cli("analyze", str(path), "--format", "json", "--show-literals")
    assert result.returncode == 0, result.stderr
    assert any(literal in result.stdout for literal in literals if literal)


@pytest.mark.parametrize("output_format", ["text", "json", "markdown"])
def test_show_literals_numeric_positive_control(output_format: str):
    path = FIXTURES / "mssamples_compare1_slow.sqlplan"
    _, numbers = fixture_literals(path)
    result = run_cli("analyze", str(path), "--format", output_format, "--show-literals")
    assert result.returncode == 0, result.stderr
    assert_analyze_format(result.stdout, output_format)
    # Markdown renders no statement text for this fixture, even with literals
    # enabled; its numeric SQL check sees only numbers in finding expressions.
    assert leaked_numeric_literals(result.stdout, numbers), f"no numeric SQL literal detected in {output_format} output"
