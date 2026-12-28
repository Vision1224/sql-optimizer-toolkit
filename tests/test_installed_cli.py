"""Exercise the console script from a real installed environment.

The session fixture builds the package with ``pip install`` into a temporary
virtual environment. If the environment cannot build the wheel, the tests skip
rather than silently testing the source tree.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def installed_sqlopt(tmp_path_factory) -> Path:
    venv = tmp_path_factory.mktemp("sqlopt-venv")
    create = subprocess.run(
        [sys.executable, "-m", "venv", "--system-site-packages", str(venv)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if create.returncode != 0:
        pytest.skip(f"cannot create virtual environment: {create.stderr[-200:]}")
    pip = venv / "bin" / "pip"
    if not pip.exists():
        pytest.skip("virtual environment has no pip")
    install = subprocess.run(
        [
            str(pip),
            "install",
            "--quiet",
            "--no-deps",
            "--no-build-isolation",
            str(ROOT),
        ],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    if install.returncode != 0:
        pytest.skip(f"cannot build/install package: {install.stderr[-300:]}")
    script = venv / "bin" / "sqlopt"
    if not script.exists():
        pytest.skip("console script was not installed")
    return script


def _run(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(script), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_installed_version(installed_sqlopt, tmp_path):
    result = _run(installed_sqlopt, "--version", cwd=tmp_path)
    assert result.returncode == 0
    assert result.stdout.strip() == "sqlopt 0.1.0rc1"


def test_installed_demo_uses_package_data(installed_sqlopt, tmp_path):
    result = _run(installed_sqlopt, "demo", "--format", "json", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["verified"] is True
    assert payload["deterministic"] is True


def test_installed_analyze_from_unrelated_cwd(installed_sqlopt, tmp_path, baseline_path):
    plan = tmp_path / "plan.sqlplan"
    plan.write_bytes(baseline_path.read_bytes())
    result = _run(installed_sqlopt, "analyze", str(plan), "--format", "json", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["schema"] == "sqlopt.report/v1"


def test_installed_help_lists_commands(installed_sqlopt, tmp_path):
    result = _run(installed_sqlopt, "--help", cwd=tmp_path)
    assert result.returncode == 0
    assert "analyze" in result.stdout
    assert "compare" in result.stdout
    assert "demo" in result.stdout
