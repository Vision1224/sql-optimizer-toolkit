from __future__ import annotations

import subprocess
import sys
import tomllib
import zipfile
from importlib.resources import files
from pathlib import Path

from sql_optimizer_toolkit import __version__

ROOT = Path(__file__).resolve().parents[1]


def _project() -> dict:
    with (ROOT / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)["project"]


def test_version_matches_pyproject():
    assert _project()["version"] == __version__


def test_console_script_is_declared():
    assert _project()["scripts"]["sqlopt"] == "sql_optimizer_toolkit.cli:main"


def test_package_data_covers_demo_plans():
    tool = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]
    assert "demo/plans/*.sqlplan" in tool["setuptools"]["package-data"]["sql_optimizer_toolkit"]


def test_public_fixture_plans_are_not_wheel_package_data():
    tool = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]
    packages = tool["setuptools"]["packages"]["find"]["include"]
    package_data = tool["setuptools"].get("package-data", {})
    assert packages == ["sql_optimizer_toolkit*"]
    assert all("tests/fixtures/public_plans" not in pattern for patterns in package_data.values() for pattern in patterns)


def test_wheel_does_not_include_tests(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "-w", str(tmp_path), str(ROOT)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    wheel = next(tmp_path.glob("*.whl"))
    with zipfile.ZipFile(wheel) as archive:
        assert not any(name.startswith("tests/") for name in archive.namelist())


def test_demo_plans_are_importable_resources():
    plans = files("sql_optimizer_toolkit.demo").joinpath("plans")
    names = sorted(item.name for item in plans.iterdir() if item.name.endswith(".sqlplan"))
    assert names == ["checkout_actual.sqlplan", "orders_baseline.sqlplan", "orders_optimized.sqlplan"]


def test_no_runtime_dependencies():
    assert _project()["dependencies"] == []
