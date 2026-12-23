# Changelog

## 0.1.0rc1 — 2026-12-23

Initial release candidate.

- Static ShowPlan XML parsing with bounded, DTD-free loading.
- Deterministic findings for scans, missing indexes, spills, implicit conversions, key lookups, cardinality mismatches, memory grants, scalar UDFs, optimizer aborts, and unknown warnings.
- Missing-index DDL suggestions with escaped identifiers and deterministic index names.
- Text, JSON (`sqlopt.report/v1`), and Markdown reports.
- Baseline-to-candidate comparison (`sqlopt.comparison/v1`) with regression gate.
- Bundled synthetic demo (`sqlopt.demo/v1`) with a reproducible SHA-256.
- Installed console-script tests and clean-install verification.
