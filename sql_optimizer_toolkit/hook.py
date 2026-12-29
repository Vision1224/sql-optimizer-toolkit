"""pre-commit entry point: ``sqlopt analyze`` takes one plan, hooks pass many."""

from __future__ import annotations

import argparse

from .cli import main as sqlopt
from .model import SEVERITIES


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sqlopt-hook")
    parser.add_argument("--fail-on", choices=SEVERITIES, default="high")
    args, rest = parser.parse_known_args(argv)
    # Filenames come from pre-commit and may start with "-".
    unknown = [item for item in rest if not item.endswith(".sqlplan")]
    if unknown:
        parser.error("unrecognized arguments: " + " ".join(unknown))
    codes = [sqlopt(["analyze", "--fail-on", args.fail_on, "--", plan]) for plan in rest]
    return max(codes, default=0)
