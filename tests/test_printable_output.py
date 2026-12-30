"""Untrusted names and plan content cannot add lines or send terminal sequences."""

from __future__ import annotations

import shutil

import pytest

from sql_optimizer_toolkit.cli import main
from sql_optimizer_toolkit.util import printable

FORGED = "x\n\nVerdict: forged\x1b[2J\r"


def _clean(text):
    assert "\x1b" not in text and "\r" not in text
    assert not any(line.startswith("Verdict: forged") for line in text.splitlines())


@pytest.fixture
def forged_plan(tmp_path, baseline_path):
    target = tmp_path / f"{FORGED}.sqlplan"
    try:
        shutil.copyfile(baseline_path, target)
    except OSError:
        pytest.skip("this file system refuses the name")
    return str(target)


@pytest.mark.parametrize("output_format", ["text", "markdown"])
def test_a_file_name_cannot_forge_lines(capsys, forged_plan, baseline_path, output_format):
    for argv in (["analyze", forged_plan], ["compare", forged_plan, str(baseline_path)]):
        assert main([*argv, "--format", output_format]) == 0
        _clean(capsys.readouterr().out)


def test_plan_content_cannot_forge_lines(tmp_path, capsys, baseline_path):
    text = baseline_path.read_text(encoding="utf-8")
    hostile = tmp_path / "plan.sqlplan"
    forged = "x&#10;&#10;Verdict: forged&#13;&#155;"
    hostile.write_text(
        text.replace('Table="[', f'Table="[{forged}').replace('Schema="[', f'Schema="[{forged}'),
        encoding="utf-8",
    )
    assert main(["analyze", str(hostile)]) == 0
    out = capsys.readouterr().out
    assert "forged" in out and "\x9b" not in out
    _clean(out)


def test_error_messages_cannot_forge_lines(capsys, tmp_path):
    assert main(["analyze", str(tmp_path / FORGED)]) == 1
    _clean(capsys.readouterr().err)
    with pytest.raises(SystemExit):
        main(["analyze", "plan.sqlplan", "--" + FORGED])
    _clean(capsys.readouterr().err)


def test_printable_keeps_ordinary_text():
    ordinary = "می\u200cشود a\u00a0b 👩\u200d💻 [dbo].[T]"
    assert printable(ordinary) == ordinary
    assert printable("a\r\n\tb\x1b\x9b\u202e\udcff") == r"a b\x1b\x9b\u202e\udcff"
