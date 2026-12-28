"""Recruiter-friendly synthetic demo built from bundled ShowPlan files."""

from __future__ import annotations

import hashlib
import json
from importlib.resources import files
from typing import Any

from ..compare import compare_reports, render_comparison
from ..model import DEMO_SCHEMA_ID
from ..parser import ParseLimits, parse_plan
from ..report import build_report, render
from ..rules import RuleConfig, analyze

BASELINE_PLAN = "orders_baseline.sqlplan"
CANDIDATE_PLAN = "orders_optimized.sqlplan"
ACTUAL_PLAN = "checkout_actual.sqlplan"
_TOOL_NAME = "sql-optimizer-toolkit"


def plan_bytes(name: str) -> bytes:
    return files("sql_optimizer_toolkit.demo").joinpath("plans", name).read_bytes()


def _demote_headings(text: str, levels: int = 2) -> str:
    prefix = "#" * levels
    return "\n".join(prefix + line if line.startswith("#") else line for line in text.splitlines())


def _summary(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "cost": report["plan"]["total_estimated_cost"],
        "summary": report["summary"],
        "metrics": report["plan"]["metrics"],
        "findings": [
            {
                "severity": finding["severity"],
                "code": finding["code"],
                "title": finding["title"],
            }
            for finding in report["findings"]
        ],
    }


def _canonical_hash(baseline: dict[str, Any], candidate: dict[str, Any], comparison: Any) -> str:
    payload = {
        "baseline": baseline,
        "candidate": candidate,
        "comparison": comparison.to_canonical(),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _build_report(
    name: str,
    *,
    tool_version: str,
    top: int,
    limits: ParseLimits,
    config: RuleConfig,
    limits_payload: dict[str, Any] | None,
    redact_literals: bool,
) -> dict[str, Any]:
    parsed = parse_plan(
        plan_bytes(name),
        limits=limits,
        source_name=name,
        redact_literals=redact_literals,
    )
    return build_report(
        parsed,
        analyze(parsed, config),
        tool_version=tool_version,
        top=top,
        limits=limits_payload,
    )


def build_demo(
    *,
    tool_version: str,
    output_format: str = "text",
    top: int = 8,
    limits: ParseLimits | None = None,
    config: RuleConfig | None = None,
    limits_payload: dict[str, Any] | None = None,
    redact_literals: bool = True,
) -> tuple[str, dict[str, Any]]:
    active_limits = limits or ParseLimits()
    active_config = config or RuleConfig()
    baseline_report = _build_report(
        BASELINE_PLAN,
        tool_version=tool_version,
        top=top,
        limits=active_limits,
        config=active_config,
        limits_payload=limits_payload,
        redact_literals=redact_literals,
    )
    candidate_report = _build_report(
        CANDIDATE_PLAN,
        tool_version=tool_version,
        top=top,
        limits=active_limits,
        config=active_config,
        limits_payload=limits_payload,
        redact_literals=redact_literals,
    )
    comparison = compare_reports(baseline_report, candidate_report)
    first_hash = _canonical_hash(baseline_report, candidate_report, comparison)

    # Rebuild once to prove the demo is byte-deterministic.
    baseline_again = _build_report(
        BASELINE_PLAN,
        tool_version=tool_version,
        top=top,
        limits=active_limits,
        config=active_config,
        limits_payload=limits_payload,
        redact_literals=redact_literals,
    )
    candidate_again = _build_report(
        CANDIDATE_PLAN,
        tool_version=tool_version,
        top=top,
        limits=active_limits,
        config=active_config,
        limits_payload=limits_payload,
        redact_literals=redact_literals,
    )
    comparison_again = compare_reports(baseline_again, candidate_again)
    deterministic = first_hash == _canonical_hash(baseline_again, candidate_again, comparison_again)

    manifest = {
        "schema": DEMO_SCHEMA_ID,
        "tool": {"name": _TOOL_NAME, "version": tool_version},
        "plans": {
            "baseline": BASELINE_PLAN,
            "candidate": CANDIDATE_PLAN,
            "actual": ACTUAL_PLAN,
        },
        "baseline": _summary(baseline_report),
        "candidate": _summary(candidate_report),
        "comparison": comparison.to_canonical(),
        "report_sha256": first_hash,
        "deterministic": deterministic,
        "formats": ["text", "json", "markdown"],
        "reproduce": "sqlopt demo --format markdown",
    }
    verified = (
        deterministic
        and comparison.verdict == "improved"
        and baseline_report["summary"]["high"] > 0
        and candidate_report["summary"]["high"] == 0
    )
    manifest["verified"] = verified

    if output_format == "json":
        return json.dumps(manifest, sort_keys=True, indent=2, ensure_ascii=False) + "\n", manifest
    if output_format == "markdown":
        text = "\n".join(
            [
                f"# SQL Optimizer Toolkit {tool_version} synthetic demo",
                "",
                "## Baseline plan",
                "",
                _demote_headings(render(baseline_report, "markdown").strip()),
                "",
                "## Candidate plan",
                "",
                _demote_headings(render(candidate_report, "markdown").strip()),
                "",
                "## Comparison",
                "",
                _demote_headings(render_comparison(comparison, "markdown").strip()),
                "",
                "## Takeaway",
                "",
                (
                    f"The candidate reduces estimated cost by {abs(comparison.delta_pct):.2f}% "
                    f"and removes the baseline high-severity findings. "
                    f"Demo verified: **{verified}**."
                ),
                "",
                "Reproduce with `sqlopt demo --format markdown`.",
                "",
            ]
        )
        return text, manifest
    if output_format != "text":
        raise ValueError(f"unsupported output format: {output_format!r}")
    text = "\n".join(
        [
            f"SQL Optimizer Toolkit {tool_version} - synthetic demo",
            "=" * 72,
            f"Baseline:  {BASELINE_PLAN}  cost={baseline_report['plan']['total_estimated_cost']:.6f}",
            f"Candidate: {CANDIDATE_PLAN}  cost={candidate_report['plan']['total_estimated_cost']:.6f}",
            f"Verdict: {comparison.verdict.upper()} ({comparison.delta_pct:+.2f}%)",
            f"Demo verified: {verified}   Deterministic: {deterministic}",
            "",
            "Baseline report",
            "---------------",
            render(baseline_report, "text").strip(),
            "",
            "Candidate report",
            "----------------",
            render(candidate_report, "text").strip(),
            "",
            "Comparison",
            "----------",
            render_comparison(comparison, "text").strip(),
            "",
            "Takeaway",
            "--------",
            (
                f"The candidate reduces estimated cost by {abs(comparison.delta_pct):.2f}% and removes "
                "the baseline high-severity findings. This is static estimate analysis; no SQL was executed."
            ),
            "",
            "Reproduce: sqlopt demo --format markdown",
            "",
        ]
    )
    return text, manifest
