"""Exercise the console script from a wheel installed in a clean venv."""

from __future__ import annotations

import importlib.metadata
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _build_backend_prerequisite_error() -> str | None:
    try:
        version = importlib.metadata.version("setuptools")
    except importlib.metadata.PackageNotFoundError:
        return "setuptools>=68 is missing"
    numbers = tuple(int(part) for part in re.match(r"\d+(?:\.\d+)*", version).group().split("."))
    if numbers >= (70, 1):
        return None
    if numbers >= (68,):
        try:
            importlib.metadata.version("wheel")
        except importlib.metadata.PackageNotFoundError:
            return "wheel is missing (required with setuptools>=68,<70.1)"
        return None
    return f"setuptools>=68 is required; found setuptools {version}"


def _run(command: list[str], *, cwd: Path, env=None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _clean_pip_env() -> dict[str, str]:
    env = os.environ.copy()
    for name in tuple(env):
        if name.startswith("PIP_"):
            env.pop(name)
    env.pop("PYTHONPATH", None)
    env.update(
        {
            "PIP_CONFIG_FILE": os.devnull,
            "PIP_NO_INPUT": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        }
    )
    return env


@pytest.fixture(scope="session")
def installed_sqlopt(tmp_path_factory):
    prerequisite_error = _build_backend_prerequisite_error()
    if prerequisite_error:
        pytest.skip(f"outer interpreter build backend prerequisite missing: {prerequisite_error}")

    tmp = tmp_path_factory.mktemp("sqlopt-wheel")
    outside_cwd = tmp_path_factory.mktemp("sqlopt-installed-cwd")
    wheelhouse = tmp / "wheelhouse"
    wheelhouse.mkdir()
    env = _clean_pip_env()
    build = _run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-index",
            "--disable-pip-version-check",
            "--no-deps",
            "--no-build-isolation",
            "-w",
            str(wheelhouse),
            str(ROOT),
        ],
        cwd=tmp,
        env=env,
    )
    assert build.returncode == 0, f"wheel build failed:\n{build.stdout}\n{build.stderr}"
    wheels = list(wheelhouse.glob("*.whl"))
    assert wheels, "wheel build succeeded but produced no wheel"
    wheel = wheels[0]

    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
    assert any(name.startswith("sql_optimizer_toolkit/demo/plans/") and name.endswith(".sqlplan") for name in names)
    assert not any(name.startswith("tests/") or "/tests/" in name for name in names)

    venv = tmp / "venv"
    create = _run([sys.executable, "-m", "venv", str(venv)], cwd=tmp)
    assert create.returncode == 0, f"venv creation failed:\n{create.stdout}\n{create.stderr}"
    if os.name == "nt":
        scripts = venv / "Scripts"
        python = scripts / "python.exe"
        script = scripts / "sqlopt.exe"
    else:
        scripts = venv / "bin"
        python = scripts / "python"
        script = scripts / "sqlopt"
    assert python.is_file(), f"venv Python is missing: {python}"
    cfg = (venv / "pyvenv.cfg").read_text(encoding="utf-8").lower()
    assert "include-system-site-packages = false" in cfg
    prefix = _run([str(python), "-c", "import sys; print(sys.prefix)"], cwd=tmp)
    assert prefix.returncode == 0, prefix.stderr
    assert Path(prefix.stdout.strip()).resolve() != Path(sys.prefix).resolve()

    install = _run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--no-index",
            "--disable-pip-version-check",
            "--no-deps",
            str(wheel),
        ],
        cwd=tmp,
        env=env,
    )
    assert install.returncode == 0, f"wheel install failed:\n{install.stdout}\n{install.stderr}"
    assert script.is_file(), f"installed console script is missing: {script}"

    module = _run(
        [str(python), "-c", "import sql_optimizer_toolkit as m; print(m.__file__)"], cwd=outside_cwd, env=env
    )
    assert module.returncode == 0, module.stderr
    module_path = Path(module.stdout.strip()).resolve()
    assert module_path.is_relative_to(venv.resolve()), f"package imported outside venv: {module_path}"
    source_package = (ROOT / "sql_optimizer_toolkit").resolve()
    assert not module_path.is_relative_to(source_package), f"package imported from source tree: {module_path}"
    return script, env, module_path.parent, outside_cwd


def test_installed_version(installed_sqlopt, tmp_path):
    script, env, _, outside_cwd = installed_sqlopt
    result = _run([str(script), "--version"], cwd=outside_cwd, env=env)
    assert result.returncode == 0
    assert result.stdout.strip() == "sqlopt 0.1.0rc1"


def test_installed_demo_uses_package_data(installed_sqlopt, tmp_path):
    script, env, _, outside_cwd = installed_sqlopt
    result = _run([str(script), "demo", "--format", "json"], cwd=outside_cwd, env=env)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["verified"] is True
    assert payload["deterministic"] is True


def test_installed_analyze_from_unrelated_cwd(installed_sqlopt, tmp_path, baseline_path):
    script, env, _, outside_cwd = installed_sqlopt
    plan = tmp_path / "plan.sqlplan"
    plan.write_bytes(baseline_path.read_bytes())
    result = _run([str(script), "analyze", str(plan), "--format", "json"], cwd=outside_cwd, env=env)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["schema"] == "sqlopt.report/v1"


def test_installed_analyze_copied_demo_and_missing_file(installed_sqlopt, tmp_path):
    script, env, package_dir, outside_cwd = installed_sqlopt
    plan = tmp_path / "installed-demo.sqlplan"
    plan.write_bytes((package_dir / "demo" / "plans" / "orders_baseline.sqlplan").read_bytes())
    result = _run([str(script), "analyze", str(plan), "--format", "json"], cwd=outside_cwd, env=env)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["schema"] == "sqlopt.report/v1"

    missing = _run([str(script), "analyze", str(tmp_path / "missing.sqlplan")], cwd=outside_cwd, env=env)
    assert missing.returncode != 0
    assert missing.stderr.strip()


def test_installed_help_lists_commands(installed_sqlopt, tmp_path):
    script, env, _, outside_cwd = installed_sqlopt
    result = _run([str(script), "--help"], cwd=outside_cwd, env=env)
    assert result.returncode == 0
    assert "analyze" in result.stdout
    assert "compare" in result.stdout
    assert "demo" in result.stdout
