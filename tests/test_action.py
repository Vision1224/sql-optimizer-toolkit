"""The action's log must not act on workflow commands that come from a plan file."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ACTION = Path(__file__).resolve().parents[1] / "action.yml"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None, reason="needs a POSIX bash"
)


def _script() -> str:
    """The body of the last ``run: |`` step."""

    block = ACTION.read_text(encoding="utf-8").rsplit("run: |\n", 1)[1]
    return textwrap.dedent(block)


def _run(tmp_path, status, **env):
    fake = tmp_path / "sqlopt"
    fake.write_text(
        f"#!/bin/sh\necho '##[error]from the plan'\necho '::error::on stderr' >&2\nexit {status}\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    environment = {"BASELINE": "", "SARIF_FILE": "", "FAIL_ON": "high", "PLAN": "p.sqlplan", **env}
    environment["PATH"] = f"{tmp_path}{os.pathsep}{os.environ['PATH']}"
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", _script()],
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize("status", [0, 3])
@pytest.mark.parametrize("env", [{}, {"BASELINE": "b.sqlplan"}, {"SARIF_FILE": "s.sarif"}])
def test_tool_output_is_wrapped_and_exit_code_kept(tmp_path, status, env):
    done = _run(tmp_path, status, **env)
    assert done.returncode == status
    # Both streams must be inside the pause, so they share one pipe.
    assert done.stderr == ""
    lines = done.stdout.splitlines()
    assert lines[0].startswith("::stop-commands::")
    token = lines[0].removeprefix("::stop-commands::")
    assert len(token) >= 32
    assert lines[1:] == ["##[error]from the plan", "::error::on stderr", f"::{token}::"]


def test_the_pause_token_changes_each_run(tmp_path):
    first = _run(tmp_path, 0).stdout.splitlines()[0]
    assert first != _run(tmp_path, 0).stdout.splitlines()[0]
