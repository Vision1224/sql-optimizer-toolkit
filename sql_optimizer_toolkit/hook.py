"""pre-commit entry point: ``sqlopt analyze`` takes one plan, hooks pass many."""

from __future__ import annotations

import sys

from .cli import _Parser
from .cli import main as sqlopt
from .model import SEVERITIES


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="sqlopt-hook")
    parser.add_argument("--fail-on", choices=SEVERITIES, default="high")
    argv = sys.argv[1:] if argv is None else argv
    # Filenames come from pre-commit and may start with "-" or "-h",
    # so argparse never sees them.
    plans = [item for item in argv if item.lower().endswith(".sqlplan")]
    args = parser.parse_args([item for item in argv if item != "--" and item not in plans])
    codes = [sqlopt(["analyze", "--fail-on", args.fail_on, "--", plan]) for plan in plans]
    return max(codes, default=0)
