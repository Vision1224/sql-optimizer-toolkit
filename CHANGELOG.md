# Changelog

## 0.1.1 (not yet released)

A patch number, but it is more than bug fixes: it adds SARIF output, a GitHub Action and a
pre-commit hook, and `compare` now refuses some plans that 0.1.0 accepted.

- Packaging: PyPI metadata (SPDX license expression, project links, absolute README link)
  and a manually run publish workflow. Building from source now needs setuptools 77.0.3 or newer.
- The GitHub Action pauses workflow commands while it prints, so text inside a plan file
  cannot run workflow commands such as fake errors. Its Python calls no longer load modules
  from the checked-out repository.
- The pre-commit hook now checks `.SQLPLAN` and other capitalisations. Before, such plans
  were skipped and the commit passed.
- Text and Markdown reports and error messages keep file names and plan content on one line
  and show control characters as escapes. JSON and SARIF are unchanged.
- `compare` refuses a plan with no estimated cost (exit 1). Before, such a candidate was
  reported as improved by 100% and passed `--fail-on-regression`. It also refuses a plan
  cut off by `--max-statements` or `--max-operators`, and a non-finite `--threshold`.
- `analyze --format sarif`, a GitHub Action and a pre-commit hook.

## 0.1.0 — 2026-12-28

- Refuse an `--output` that points at an input plan instead of overwriting the plan.
- Add a fake-secret redaction test kit for CLI reports and refusal messages.

- Read real ShowPlan placement: nested child `RelOp` elements,
  `Warnings/@NoJoinPredicate`, `IndexScan/@Lookup`, `UserDefinedFunction` inside a
  Compute Scalar, `EstimatedRowsRead`/`TableCardinality`/`ActualRowsRead`,
  query-plan level `UnmatchedIndexes`, and `StmtCond`/`StmtCursor` plans.
- Compare cardinality per execution instead of comparing total actual rows with a
  per-execution estimate. Parallel operators that ran once use their total rows.
- Accept UTF-8 files that carry a stale `encoding="utf-16"` declaration.
- Redact string and Unicode string literals, integer/decimal/`0x` hex
  literals, money literals with currency signs, `--` and nested `/* ... */`
  comments, double-quoted literals when `QUOTED_IDENTIFIER` is off, and
  parameter values in every report by default; add `--show-literals` to opt
  out.
- Redact the rest of a statement after an unclosed bracket or double quote, and
  treat non-finite numeric plan attributes as missing so JSON stays valid.
- Convert the bundled baseline demo plan to the real format with
  `RunTimeInformation` counters across four threads.

## 0.1.0rc1 — 2026-12-23

Initial release candidate.

- Static ShowPlan XML parsing with bounded, DTD-free loading.
- Deterministic findings for scans, missing indexes, spills, implicit conversions, key lookups, cardinality mismatches, memory grants, scalar UDFs, optimizer aborts, and unknown warnings.
- Missing-index DDL suggestions with escaped identifiers and deterministic index names.
- Text, JSON (`sqlopt.report/v1`), and Markdown reports.
- Baseline-to-candidate comparison (`sqlopt.comparison/v1`) with regression gate.
- Bundled synthetic demo (`sqlopt.demo/v1`) with a reproducible SHA-256.
- Installed console-script tests and clean-install verification.
