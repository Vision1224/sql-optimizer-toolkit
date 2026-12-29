from __future__ import annotations

import re
import shlex
from pathlib import Path

from sql_optimizer_toolkit.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
DOCS = (ROOT / "README.md", ROOT / "docs" / "demo.md")


def _command_lines(text: str) -> list[str]:
    commands: set[str] = set()
    for match in re.finditer(r"`([^`]*?)`", text):
        candidate = match.group(1).strip()
        if _is_command(candidate):
            commands.add(_strip_comment(candidate))
    for line in text.splitlines():
        candidate = line.strip()
        if _is_command(candidate):
            commands.add(_strip_comment(candidate))
    return sorted(commands)


def _is_command(candidate: str) -> bool:
    tokens = candidate.split()
    return (
        bool(tokens)
        and tokens[0] == "sqlopt"
        and len(tokens) >= 2
        and (tokens[1].startswith("--") or tokens[1] in {"analyze", "compare", "demo"})
    )


def _strip_comment(candidate: str) -> str:
    if "  #" in candidate:
        candidate = candidate.split("  #", 1)[0]
    elif " #" in candidate:
        candidate = candidate.split(" #", 1)[0]
    return candidate.strip()


def _all_text() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in DOCS)


def test_readme_and_demo_commands_parse():
    commands = _command_lines(_all_text())
    assert len(commands) > 0
    parser = build_parser()
    for command in commands:
        try:
            parser.parse_args(shlex.split(command)[1:])
        except SystemExit as exc:
            assert exc.code in (0, None)


def test_readme_and_demo_flags_are_known():
    text = _all_text()
    flags = set(re.findall(r"--[A-Za-z][A-Za-z0-9-]*", text))
    assert flags
    parser = build_parser()
    known: set[str] = set()
    for action in parser._actions:
        known.update(action.option_strings)
    sub_action = next(
        a
        for a in parser._actions
        if isinstance(a, __import__("argparse")._SubParsersAction)
    )
    for subparser in sub_action.choices.values():
        for action in subparser._actions:
            known.update(action.option_strings)
    for flag in flags:
        assert flag in known, flag


def test_made_up_flag_is_caught():
    sample = "sqlopt analyze plan.sqlplan --definitely-not-a-real-flag\n"
    commands = _command_lines(sample)
    assert len(commands) == 1
    parser = build_parser()
    import pytest

    with pytest.raises(SystemExit):
        parser.parse_args(shlex.split(commands[0])[1:])
