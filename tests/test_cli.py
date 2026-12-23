from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "sql_optimizer_toolkit", *args],
        cwd=cwd or ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_version():
    result = run_cli("--version")
    assert result.returncode == 0
    assert result.stdout.strip() == "sqlopt 0.1.0rc1"


def test_analyze_json(baseline_path):
    result = run_cli("analyze", str(baseline_path), "--format", "json")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["schema"] == "sqlopt.report/v1"
    assert payload["summary"]["high"] == 6


def test_analyze_fail_on_high(baseline_path):
    result = run_cli("analyze", str(baseline_path), "--fail-on", "high", "--output", "-")
    assert result.returncode == 3


def test_analyze_fail_on_critical_passes(baseline_path):
    result = run_cli("analyze", str(baseline_path), "--fail-on", "critical")
    assert result.returncode == 0


def test_analyze_malformed_reports_code(tmp_path):
    bad = tmp_path / "bad.sqlplan"
    bad.write_text("<ShowPlanXML><unclosed>", encoding="utf-8")
    result = run_cli("analyze", str(bad))
    assert result.returncode == 1
    assert "sqlopt: invalid_xml:" in result.stderr


def test_analyze_output_file(tmp_path, baseline_path):
    output = tmp_path / "report.json"
    result = run_cli("analyze", str(baseline_path), "--format", "json", "--output", str(output))
    assert result.returncode == 0
    assert result.stdout == ""
    assert json.loads(output.read_text(encoding="utf-8"))["schema"] == "sqlopt.report/v1"


def test_compare_improved(baseline_path, candidate_path):
    result = run_cli("compare", str(baseline_path), str(candidate_path))
    assert result.returncode == 0
    assert "Verdict: IMPROVED" in result.stdout


def test_compare_regression_gate(baseline_path, candidate_path):
    result = run_cli(
        "compare", str(candidate_path), str(baseline_path), "--fail-on-regression"
    )
    assert result.returncode == 4
    assert "Verdict: REGRESSED" in result.stdout


def test_demo_json():
    result = run_cli("demo", "--format", "json")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["verified"] is True
    assert payload["deterministic"] is True
    assert payload["comparison"]["verdict"] == "improved"


def test_demo_markdown():
    result = run_cli("demo", "--format", "markdown")
    assert result.returncode == 0
    assert "## Takeaway" in result.stdout
    assert "Demo verified: **True**" in result.stdout


def test_file_limit_is_enforced(baseline_path):
    result = run_cli("analyze", str(baseline_path), "--max-file-bytes", "16")
    assert result.returncode == 1
    assert "plan_too_large" in result.stderr


def test_missing_plan_is_reported(tmp_path):
    result = run_cli("analyze", str(tmp_path / "missing.sqlplan"))
    assert result.returncode == 1
    assert "plan_not_found" in result.stderr


def test_invalid_format_is_usage_error(baseline_path):
    result = run_cli("analyze", str(baseline_path), "--format", "html")
    assert result.returncode == 2
