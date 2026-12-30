"""Command-line interface for static ShowPlan analysis."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .compare import compare_reports, render_comparison
from .demo import build_demo
from .model import SEVERITIES, SEVERITY_RANK
from .parser import ParseLimits, parse_plan
from .report import build_report, render
from .rules import RuleConfig, analyze
from .sarif import render_sarif
from .xmlsafe import PlanError, XmlLimits


def _positive_int(value: str) -> int:
    number = int(value)
    if not 0 < number < float("inf"):
        raise argparse.ArgumentTypeError("must be positive")
    return number


def _positive_float(value: str) -> float:
    number = float(value)
    if not 0 < number < float("inf"):
        raise argparse.ArgumentTypeError("must be positive")
    return number


def _parse_limits(args: argparse.Namespace) -> ParseLimits:
    return ParseLimits(
        xml=XmlLimits(
            max_file_bytes=args.max_file_bytes,
            max_elements=args.max_elements,
            max_depth=args.max_depth,
        ),
        max_operators=args.max_operators,
        max_statements=args.max_statements,
        max_text_chars=args.max_text_chars,
    )


def _rule_config(args: argparse.Namespace) -> RuleConfig:
    return RuleConfig(
        large_scan_rows=args.large_scan_rows,
        key_lookup_rows=args.key_lookup_rows,
        cardinality_factor=args.cardinality_factor,
        cardinality_min_actual=args.cardinality_min_actual,
        hotspot_percent=args.hotspot_percent,
        max_findings=args.max_findings,
    )


def _limits_payload(args: argparse.Namespace) -> dict[str, object]:
    return {
        "max_file_bytes": args.max_file_bytes,
        "max_elements": args.max_elements,
        "max_depth": args.max_depth,
        "max_operators": args.max_operators,
        "max_statements": args.max_statements,
        "max_text_chars": args.max_text_chars,
        "max_findings": args.max_findings,
    }


def _write(text: str, output: str, inputs: tuple[str, ...] = ()) -> None:
    if output != "-" and os.path.exists(output):
        for source in inputs:
            if os.path.samefile(output, source):
                raise ValueError(f"refusing to overwrite input plan: {source}")
    if output == "-":
        # A file name that is not valid text is shown as an escape.
        encoding = sys.stdout.encoding or "utf-8"
        sys.stdout.write(text.encode(encoding, "backslashreplace").decode(encoding))
        sys.stdout.flush()
        return
    # Encode before opening, so a failure cannot leave an emptied file.
    Path(output).write_bytes(text.encode("utf-8", "backslashreplace"))


def _report_for(path: str, args: argparse.Namespace) -> dict[str, object]:
    parsed = parse_plan(
        path,
        limits=_parse_limits(args),
        redact_literals=not args.show_literals,
    )
    analysis = analyze(parsed, _rule_config(args))
    return build_report(
        parsed,
        analysis,
        tool_version=__version__,
        top=args.top,
        limits=_limits_payload(args),
    )


def run_analyze(args: argparse.Namespace) -> int:
    report = _report_for(args.plan, args)
    if args.format == "sarif":
        text = render_sarif(report, args.plan)
    else:
        text = render(report, args.format)
    _write(text, args.output, (args.plan,))
    if args.fail_on != "none":
        threshold = SEVERITY_RANK[args.fail_on]
        if any(SEVERITY_RANK[finding["severity"]] <= threshold for finding in report["findings"]):
            return 3
    return 0


# Statements that always carry a cost when they were compiled, plan or not.
_COSTED_STATEMENTS = {"SELECT", "INSERT", "UPDATE", "DELETE", "MERGE"}


def _needs_cost(item: dict[str, Any]) -> bool:
    kind = item["statement_type"] or ""
    if item["operator_count"]:
        return True
    # "SELECT WITHOUT QUERY" (SELECT 1, SELECT @x) never has a plan or a cost.
    return kind != "SELECT WITHOUT QUERY" and kind.split(" ")[0] in _COSTED_STATEMENTS


def _require_cost(report: dict[str, Any], side: str) -> None:
    """Refuse a plan that was not fully read or costed: comparing it could pass anything."""

    if report["plan"]["truncated"]:
        raise ValueError(
            f"cannot compare: the {side} plan was cut off by a --max-statements "
            "or --max-operators limit"
        )
    needing = [item for item in report["statements"] if _needs_cost(item)]
    uncosted = any(not item["estimated_cost"] > 0 for item in needing)
    # A lone conditional statement may carry costs on its operators only; the total
    # then comes from them. Beside a costed statement they would be left out of it.
    from_operators = (
        len(needing) == 1
        and needing[0]["operator_count"]
        and not any(item["estimated_cost"] > 0 for item in report["statements"])
    )
    if (uncosted and not from_operators) or not report["plan"]["total_estimated_cost"] > 0:
        raise ValueError(
            f"cannot compare: the {side} plan has a statement or total with no estimated cost"
        )


def run_compare(args: argparse.Namespace) -> int:
    baseline = _report_for(args.baseline, args)
    candidate = _report_for(args.candidate, args)
    _require_cost(baseline, "baseline")
    _require_cost(candidate, "candidate")
    comparison = compare_reports(baseline, candidate, threshold_pct=args.threshold)
    _write(
        render_comparison(comparison, args.format), args.output, (args.baseline, args.candidate)
    )
    if args.fail_on_regression and comparison.verdict == "regressed":
        return 4
    return 0


def run_demo(args: argparse.Namespace) -> int:
    text, manifest = build_demo(
        tool_version=__version__,
        output_format=args.format,
        top=args.top,
        limits=_parse_limits(args),
        config=_rule_config(args),
        limits_payload=_limits_payload(args),
        redact_literals=not args.show_literals,
    )
    plans = Path(__file__).with_name("demo") / "plans"
    _write(text, args.output, tuple(str(plan) for plan in plans.glob("*.sqlplan")))
    return 0 if manifest.get("verified") else 1


def _add_analysis_args(
    parser: argparse.ArgumentParser, *, fail_on: bool, sarif: bool = False
) -> None:
    formats = ("text", "json", "markdown", *(("sarif",) if sarif else ()))
    parser.add_argument("--format", choices=formats, default="text")
    parser.add_argument("--output", default="-", help="write to PATH instead of stdout")
    parser.add_argument("--top", type=_positive_int, default=10, help="operators shown in reports")
    parser.add_argument("--max-file-bytes", type=_positive_int, default=20 * 1024 * 1024)
    parser.add_argument("--max-elements", type=_positive_int, default=200_000)
    parser.add_argument("--max-depth", type=_positive_int, default=256)
    parser.add_argument("--max-operators", type=_positive_int, default=20_000)
    parser.add_argument("--max-statements", type=_positive_int, default=1_000)
    parser.add_argument("--max-text-chars", type=_positive_int, default=4_000)
    parser.add_argument("--max-findings", type=_positive_int, default=200)
    parser.add_argument("--large-scan-rows", type=_positive_float, default=10_000.0)
    parser.add_argument("--key-lookup-rows", type=_positive_float, default=1_000.0)
    parser.add_argument("--cardinality-factor", type=_positive_float, default=10.0)
    parser.add_argument("--cardinality-min-actual", type=_positive_float, default=100.0)
    parser.add_argument("--hotspot-percent", type=_positive_float, default=30.0)
    parser.add_argument(
        "--show-literals",
        action="store_true",
        help="keep literals, comments, and parameter values in the output (off by default)",
    )
    if fail_on:
        parser.add_argument("--fail-on", choices=("none", *SEVERITIES), default="none")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sqlopt",
        description="Static SQL Server execution-plan analysis. No SQL is executed.",
    )
    parser.add_argument("--version", action="version", version=f"sqlopt {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze_parser = subparsers.add_parser("analyze", help="analyze one .sqlplan file")
    analyze_parser.add_argument("plan", help="path to ShowPlan XML")
    _add_analysis_args(analyze_parser, fail_on=True, sarif=True)
    analyze_parser.set_defaults(func=run_analyze)

    compare_parser = subparsers.add_parser("compare", help="compare a candidate plan with a baseline")
    compare_parser.add_argument("baseline", help="baseline ShowPlan XML")
    compare_parser.add_argument("candidate", help="candidate ShowPlan XML")
    compare_parser.add_argument("--threshold", type=_positive_float, default=5.0)
    compare_parser.add_argument("--fail-on-regression", action="store_true")
    _add_analysis_args(compare_parser, fail_on=False)
    compare_parser.set_defaults(func=run_compare)

    demo_parser = subparsers.add_parser("demo", help="run the bundled synthetic demo")
    _add_analysis_args(demo_parser, fail_on=False)
    demo_parser.set_defaults(func=run_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BrokenPipeError:
        return 0
    except PlanError as exc:
        print(f"sqlopt: {exc.code}: {exc.detail}", file=sys.stderr)
        return 1
    except (ValueError, OSError) as exc:
        print(f"sqlopt: {exc}", file=sys.stderr)
        return 1
