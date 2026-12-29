"""A report must never replace the plan it was built from."""

import os
from pathlib import Path

import pytest

from sql_optimizer_toolkit.cli import main
from sql_optimizer_toolkit.demo import builder

PLAN = builder.__file__.replace("builder.py", "plans/orders_baseline.sqlplan")


@pytest.mark.parametrize("command", ["analyze", "compare-baseline", "compare-candidate"])
def test_output_over_input_is_refused(tmp_path, capsys, command):
    original = Path(PLAN).read_bytes()
    plan = tmp_path / "plan.sqlplan"
    other = tmp_path / "other.sqlplan"
    plan.write_bytes(original)
    other.write_bytes(original)
    argv = {
        "analyze": ["analyze", str(plan)],
        "compare-baseline": ["compare", str(plan), str(other)],
        "compare-candidate": ["compare", str(other), str(plan)],
    }[command]

    assert main(argv + ["--output", str(plan)]) == 1
    assert "refusing to overwrite input" in capsys.readouterr().err
    assert plan.read_bytes() == original


def test_demo_does_not_overwrite_its_bundled_plan(capsys):
    before = Path(PLAN).read_bytes()
    try:
        assert main(["demo", "--output", PLAN]) == 1
        assert Path(PLAN).read_bytes() == before
    finally:
        Path(PLAN).write_bytes(before)


@pytest.mark.parametrize("to_file", [True, False])
def test_undecodable_plan_name(tmp_path, capfd, to_file):
    plan = tmp_path / os.fsdecode(b"bad\xff.sqlplan")
    plan.write_bytes(Path(PLAN).read_bytes())
    report = tmp_path / "report.txt"
    argv = ["analyze", str(plan)] + (["--output", str(report)] if to_file else [])

    assert main(argv) == 0
    text = report.read_text(encoding="utf-8") if to_file else capfd.readouterr().out
    assert "bad" in text
