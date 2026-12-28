"""Bundled synthetic plans and the recruiter-friendly demo builder."""

from .builder import ACTUAL_PLAN, BASELINE_PLAN, CANDIDATE_PLAN, build_demo, plan_bytes

__all__ = [
    "ACTUAL_PLAN",
    "BASELINE_PLAN",
    "CANDIDATE_PLAN",
    "build_demo",
    "plan_bytes",
]
