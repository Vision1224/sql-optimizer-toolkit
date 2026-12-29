"""pre-commit entry point: ``sqlopt analyze`` takes one plan, hooks pass many."""

from __future__ import annotations

import argparse

from .cli import main as sqlopt
from .model import SEVERITIES


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sqlopt-hook")
    parser.add_argument("--fail-on", choices=SEVERITIES, default="high")
    parser.add_argument("plans", nargs="*")
    args = parser.parse_args(argv)
    codes = [sqlopt(["analyze", "--fail-on", args.fail_on, "--", plan]) for plan in args.plans]
    return max(codes, default=0)
