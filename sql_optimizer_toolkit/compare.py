"""Baseline-to-candidate plan comparison."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from .model import Comparison
from .util import format_float, printable

_METRIC_LABELS = {
    "total_estimated_cost": "Estimated cost",
    "statement_count": "Statements",
    "operator_count": "Operators",
    "findings_total": "Findings",
    "critical": "Critical findings",
    "high": "High findings",
    "medium": "Medium findings",
    "low": "Low findings",
    "info": "Info findings",
    "missing_index_count": "Missing indexes",
    "scan_count": "Scans",
    "key_lookup_count": "Key lookups",
    "spill_count": "Spill nodes",
    "implicit_conversion_count": "Implicit conversions",
    "parameter_count": "Parameters",
    "degree_of_parallelism": "Max DOP",
}


def _value(report: dict[str, Any], metric: str) -> Any:
    if metric == "findings_total":
        return report["summary"].get("total")
    if metric in report["summary"]:
        return report["summary"][metric]
    if metric == "total_estimated_cost":
        return report["plan"]["total_estimated_cost"]
    if metric in report["plan"]["metrics"]:
        return report["plan"]["metrics"][metric]
    if metric == "degree_of_parallelism":
        return report["plan"]["degree_of_parallelism"]
    return None


def compare_reports(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    threshold_pct: float = 5.0,
) -> Comparison:
    if threshold_pct < 0:
        raise ValueError("threshold_pct must be zero or positive")
    baseline_cost = float(baseline["plan"]["total_estimated_cost"] or 0.0)
    candidate_cost = float(candidate["plan"]["total_estimated_cost"] or 0.0)
    if baseline_cost > 0:
        delta_pct = ((candidate_cost - baseline_cost) / baseline_cost) * 100.0
    elif candidate_cost == baseline_cost:
        delta_pct = 0.0
    else:
        delta_pct = 100.0 if candidate_cost > baseline_cost else -100.0
    delta_pct = round(delta_pct, 2)
    if delta_pct == 0:
        verdict = "unchanged"
    elif delta_pct <= -threshold_pct:
        verdict = "improved"
    elif delta_pct >= threshold_pct:
        verdict = "regressed"
    else:
        verdict = "unchanged"

    changes: list[dict[str, Any]] = []
    for metric, label in _METRIC_LABELS.items():
        before = _value(baseline, metric)
        after = _value(candidate, metric)
        if before is None and after is None:
            continue
        if isinstance(before, float) or isinstance(after, float):
            before_value = round(float(before or 0.0), 6)
            after_value = round(float(after or 0.0), 6)
            delta: float | int = round(after_value - before_value, 6)
        else:
            before_value = int(before or 0)
            after_value = int(after or 0)
            delta = after_value - before_value
        direction = "same" if delta == 0 else ("down" if delta < 0 else "up")
        changes.append(
            {
                "metric": metric,
                "label": label,
                "baseline": before_value,
                "candidate": after_value,
                "delta": delta,
                "direction": direction,
            }
        )
    return Comparison(
        baseline=str(baseline["plan"]["source"]),
        candidate=str(candidate["plan"]["source"]),
        baseline_cost=round(baseline_cost, 6),
        candidate_cost=round(candidate_cost, 6),
        delta_pct=delta_pct,
        verdict=verdict,
        threshold_pct=threshold_pct,
        changes=tuple(changes),
        baseline_summary=dict(baseline["summary"]),
        candidate_summary=dict(candidate["summary"]),
        baseline_metrics=dict(baseline["plan"]["metrics"]),
        candidate_metrics=dict(candidate["plan"]["metrics"]),
    )


def comparison_json(comparison: Comparison) -> str:
    return json.dumps(comparison.to_canonical(), sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _format_value(value: Any) -> str:
    if isinstance(value, float):
        return format_float(value, 6)
    return str(value)


def render_comparison_text(comparison: Comparison) -> str:
    lines = [
        "Plan comparison",
        "===============",
        f"Baseline:  {comparison.baseline}  cost={format_float(comparison.baseline_cost, 6)}",
        f"Candidate: {comparison.candidate}  cost={format_float(comparison.candidate_cost, 6)}",
        (
            f"Delta: {comparison.delta_pct:+.2f}%   Verdict: {comparison.verdict.upper()} "
            f"(threshold {comparison.threshold_pct:.2f}%)"
        ),
        "",
        "Metric changes",
        "--------------",
    ]
    for change in comparison.changes:
        lines.append(
            f"  {change['label']:<24} {_format_value(change['baseline']):>12} -> "
            f"{_format_value(change['candidate']):>12}  ({change['direction']})"
        )
    return "\n".join(lines) + "\n"


def render_comparison_markdown(comparison: Comparison) -> str:
    lines = [
        f"# Plan comparison: {comparison.verdict.upper()}",
        "",
        "| Metric | Baseline | Candidate | Change |",
        "| --- | ---: | ---: | --- |",
        (
            f"| Cost | {format_float(comparison.baseline_cost, 6)} | "
            f"{format_float(comparison.candidate_cost, 6)} | {comparison.delta_pct:+.2f}% |"
        ),
        f"| Verdict | - | - | **{comparison.verdict.upper()}** |",
        "",
        "| Metric | Baseline | Candidate | Direction |",
        "| --- | ---: | ---: | --- |",
    ]
    for change in comparison.changes:
        lines.append(
            f"| {change['label']} | {_format_value(change['baseline'])} | "
            f"{_format_value(change['candidate'])} | {change['direction']} |"
        )
    lines.extend(
        [
            "",
            f"Threshold: {comparison.threshold_pct:.2f}%. Negative cost deltas indicate improvement.",
        ]
    )
    return "\n".join(lines) + "\n"


def render_comparison(comparison: Comparison, output_format: str) -> str:
    if output_format == "json":
        return comparison_json(comparison)
    comparison = replace(
        comparison,
        baseline=printable(comparison.baseline),
        candidate=printable(comparison.candidate),
    )
    if output_format == "markdown":
        return render_comparison_markdown(comparison)
    if output_format == "text":
        return render_comparison_text(comparison)
    raise ValueError(f"unsupported output format: {output_format!r}")
