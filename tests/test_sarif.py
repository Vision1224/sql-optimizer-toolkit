import json
import os
import sys
from pathlib import Path

import pytest

from sql_optimizer_toolkit.cli import main
from sql_optimizer_toolkit.hook import main as hook

PLANS = Path(__file__).parent.parent / "sql_optimizer_toolkit" / "demo" / "plans"
BASELINE = str(PLANS / "orders_baseline.sqlplan")


def test_sarif_lists_every_finding(capsys):
    assert main(["analyze", BASELINE, "--format", "json"]) == 0
    findings = json.loads(capsys.readouterr().out)["findings"]
    assert findings

    assert main(["analyze", BASELINE, "--format", "sarif"]) == 0
    run = json.loads(capsys.readouterr().out)["runs"][0]
    assert [result["ruleId"] for result in run["results"]] == [f["code"] for f in findings]
    rules = {rule["id"] for rule in run["tool"]["driver"]["rules"]}
    for result in run["results"]:
        assert result["ruleId"] in rules
        assert result["level"] in {"error", "warning", "note"}
        uri = result["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        assert uri.endswith("orders_baseline.sqlplan")
        assert not uri.startswith("/")


def test_hook_checks_every_plan_and_keeps_the_worst_exit_code(capsys):
    optimized = str(PLANS / "orders_optimized.sqlplan")

    assert hook([]) == 0
    assert hook(["--fail-on", "low", optimized, BASELINE]) == 3
    assert hook([BASELINE, "missing.sqlplan", optimized]) == 3
    capsys.readouterr()


@pytest.mark.skipif(sys.platform != "linux", reason="needs a byte filename")
def test_sarif_encodes_a_file_name_that_is_not_utf8(tmp_path, capsys):
    plan = tmp_path / os.fsdecode(b"p\xff.sqlplan")
    plan.write_bytes(Path(BASELINE).read_bytes())

    assert main(["analyze", str(plan), "--format", "sarif"]) == 0
    result = json.loads(capsys.readouterr().out)["runs"][0]["results"][0]
    uri = result["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
    assert uri.endswith("p%FF.sqlplan")


def test_each_result_names_what_it_found(capsys):
    assert main(["analyze", BASELINE, "--format", "sarif"]) == 0
    run = json.loads(capsys.readouterr().out)["runs"][0]
    messages = " ".join(result["message"]["text"] for result in run["results"])
    assert "OrderLines" in messages


@pytest.mark.parametrize("name", ["-x.sqlplan", "-h.sqlplan", "-hx.sqlplan"])
def test_hook_accepts_a_plan_name_starting_with_a_dash(name, tmp_path, monkeypatch, capsys):
    (tmp_path / name).write_bytes(Path(BASELINE).read_bytes())
    monkeypatch.chdir(tmp_path)

    assert hook(["--fail-on", "low", name]) == 3
    assert hook(["--fail-on", "low", "--", name]) == 3
    capsys.readouterr()
