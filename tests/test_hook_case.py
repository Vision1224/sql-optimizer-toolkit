"""SSMS keeps whatever case the user typed, so .SQLPLAN files are plans too."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sql_optimizer_toolkit.hook import main as hook

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "sql_optimizer_toolkit" / "demo" / "plans" / "orders_baseline.sqlplan"


@pytest.mark.parametrize("name", ["a.sqlplan", "A.SQLPLAN", "A.SqlPlan"])
def test_pre_commit_selects_the_file(name):
    manifest = (ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
    pattern = re.search(r"^\s*files:\s*(\S+)\s*$", manifest, re.MULTILINE).group(1)
    assert re.search(pattern, name)


def test_hook_analyzes_an_upper_case_plan(tmp_path, capsys):
    plan = tmp_path / "ORDERS.SQLPLAN"
    plan.write_bytes(PLAN.read_bytes())
    assert hook(["--fail-on", "low", str(plan)]) == 3
