# SQL Optimizer Toolkit

Static SQL Server execution-plan analysis for support engineers and release reviews.

`sqlopt` reads ShowPlan XML, explains cost hotspots, flags risky operators and warnings, proposes missing-index DDL, and compares a candidate plan with a baseline. It never connects to a database and never executes SQL.

```bash
pip install "git+https://github.com/Vision1224/sql-optimizer-toolkit"
sqlopt demo
```

**Version:** `0.1.1` · Python 3.11+ · no runtime dependencies.

## 60-second demo

```bash
git clone https://github.com/Vision1224/sql-optimizer-toolkit.git
cd sql-optimizer-toolkit
python -m venv .venv
. .venv/bin/activate
pip install -e ".[test]"

sqlopt demo
```

The demo analyzes a synthetic baseline plan, analyzes an optimized candidate, and prints a verdict:

```text
Baseline:  orders_baseline.sqlplan  cost=42.500000
Candidate: orders_optimized.sqlplan  cost=3.200000
Verdict: IMPROVED (-92.47%)
Demo verified: True   Deterministic: True
```

Run `sqlopt demo --format markdown` for a portfolio-ready report.

## Why it exists

Execution plans are where SQL Server performance work becomes concrete, but the XML is hard to review in a pull request or an incident channel. This toolkit turns a `.sqlplan` file into a short, deterministic report that a support engineer, DBA, or reviewer can act on:

- what the optimizer estimated and what actually happened;
- which operator dominates the cost;
- which warnings need attention before a release;
- which index the optimizer asked for, with ready-to-review DDL;
- whether a candidate plan improved or regressed against a baseline.

It is intentionally static and offline: no connection strings, no credentials, no SQL execution.

## What it finds

| Finding | Severity | Signal |
| --- | --- | --- |
| `no-join-predicate` | critical | `NoJoinPredicate="true"` on `<Warnings>` (real plans use the attribute; the element form is also read). |
| `missing-index` | high / medium / low | `MissingIndexes` impact and columns; emits `CREATE NONCLUSTERED INDEX` DDL. |
| `table-scan-large` | high | Scan reads at least `--large-scan-rows` rows (default 10,000), using `EstimatedRowsRead`, `TableCardinality`, `EstimateRows`, or `ActualRowsRead`. |
| `tempdb-spill` | high | `SpillToTempDb`, `SortSpillDetails`, or `HashSpillDetails`. |
| `implicit-conversion` | high | `PlanAffectingConvert` or `CONVERT_IMPLICIT` in a predicate. |
| `memory-grant-warning` | high | `MemoryGrantWarning`, at operator or plan level. |
| `key-lookup-hot` | medium | `IndexScan`/`TableScan` `Lookup="true"` or a Key/RID lookup observes at least `--key-lookup-rows` rows (default 1,000). |
| `cardinality-mismatch` | medium | Leaf rows per execution are off by at least `--cardinality-factor` (default 10x) from `EstimateRows`. A parallel operator that ran once is compared using its total rows. |
| `scalar-udf` | medium | `User Defined Function` operator, or a `<UserDefinedFunction>` inside a Compute Scalar. |
| `unmatched-index` | medium | `UnmatchedIndexes` warning attribute or query-plan element. |
| `optimizer-timeout` | medium | `StatementOptmEarlyAbortReason=TimeOut`. |
| `parameterized-plan` | info | Plan was compiled with parameter values; validate with representative values. |
| `cost-hotspot` | info | Operator dominates statement estimated cost. |
| `plan-warning` | low | Unrecognized warning, preserved rather than dropped. |

## Commands

```bash
# Analyze one plan as text, JSON, or Markdown
sqlopt analyze plan.sqlplan
sqlopt analyze plan.sqlplan --format json
sqlopt analyze plan.sqlplan --format markdown --output report.md

# String, numeric, money, and parameter values, plus comments, are redacted
# with [redacted] by default. Opt in to printing them (local debugging only):
sqlopt analyze plan.sqlplan --show-literals

# Gate a CI job on severity
sqlopt analyze plan.sqlplan --fail-on high      # exit 3 when a high/critical finding exists

# Compare a candidate with a baseline (exit 1 without estimated costs, or past --max-statements or --max-operators)
sqlopt compare before.sqlplan after.sqlplan
sqlopt compare before.sqlplan after.sqlplan --fail-on-regression   # exit 4 on regression

# Reproducible synthetic demonstration
sqlopt demo
sqlopt demo --format json
```

Exit codes:

| Code | Meaning |
| ---: | --- |
| `0` | Success; no gate failed. |
| `1` | Operational error, parse error, or invalid configuration. |
| `2` | Command-line usage error. |
| `3` | `--fail-on` severity threshold met. |
| `4` | `--fail-on-regression` and the candidate regressed. |

## In CI and before commits

GitHub Actions (pin `@main` to a commit SHA). With `baseline`, the job fails if the plan regressed:

```yaml
- uses: actions/checkout@v4
- uses: Vision1224/sql-optimizer-toolkit@main
  with:
    plan: plans/checkout.sqlplan
    baseline: plans/checkout.baseline.sqlplan
```

To show findings in code scanning, use `sarif-file` without `baseline`:

```yaml
permissions:
  contents: read
  security-events: write
steps:
  - uses: actions/checkout@v4
  - uses: Vision1224/sql-optimizer-toolkit@main
    with:
      plan: plans/checkout.sqlplan
      sarif-file: sqlopt.sarif
  - uses: github/codeql-action/upload-sarif@v4
    if: always()
    with:
      sarif_file: sqlopt.sarif
```

[pre-commit](https://pre-commit.com/), in `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/Vision1224/sql-optimizer-toolkit
    rev: <commit SHA>
    hooks:
      - id: sqlopt
```

`sqlopt analyze plan.sqlplan --format sarif` writes the findings as SARIF.

## Report formats

- **Text** — incident-channel friendly, with findings, top operators, and DDL.
- **JSON** — stable `sqlopt.report/v1` schema, sorted keys, fixed precision.
- **Markdown** — tables and SQL fences for a PR, wiki, or portfolio page.

All formats redact string and Unicode string literals (`'...'`, `N'...'`), numeric and `0x` hex literals, money literals (including `$`, `€`, `£`, and other currency signs with optional signs and separators), comments (`--` and nested `/* ... */`), and parameter values with a fixed `[redacted]` marker by default. When the statement's `StatementSetOptions` has `QUOTED_IDENTIFIER="false"`, double-quoted values are treated as literals and redacted too; double-quoted identifiers are kept when it is true or absent. `--show-literals` opts out.

The comparison report uses `sqlopt.comparison/v1`. The demo manifest uses `sqlopt.demo/v1` and includes a SHA-256 over the canonical baseline/candidate/comparison payload.

## Safety and bounded resources

- No database connection, no SQL execution, no network access.
- DTD and ENTITY declarations are rejected before parsing; external entities are never resolved.
- Plan size, XML element count, XML depth, statement count, operator count, text length, finding count, and displayed operators are all bounded.
- String and Unicode string literals, numeric and `0x` hex literals, money literals, comments, double-quoted literals under `QUOTED_IDENTIFIER="false"`, and compiled/runtime parameter values are redacted with `[redacted]` by default. `--show-literals` opts out.
- Unknown warnings are retained as low-severity findings instead of being silently dropped.
- Output ordering and float formatting are deterministic; the demo rebuilds its own reports and compares the SHA-256.

Default ceilings: 20 MiB file, 200,000 XML elements, depth 256, 20,000 operators, 1,000 statements, 4,000 characters of statement text, 200 findings, 10 displayed operators.

## Install

```bash
# from the cloned repository, inside a virtual environment
pip install .
sqlopt --version
```

For development:

```bash
pip install -e ".[test]"
python -m pytest
```

The installed-CLI tests build the package into a temporary virtual environment and exercise the `sqlopt` console script from an unrelated working directory. If the environment has no build tooling (`setuptools>=77.0.3`, which new virtual environments on Python 3.12+ do not include), those tests skip rather than testing the source tree by accident. Property-based tests use Hypothesis to generate valid ShowPlan documents, SQL fragments, and comparison inputs, then assert exact parsed fields, counts, and rendered values.

## Project layout

```text
sql_optimizer_toolkit/
  xmlsafe.py       bounded, DTD-free XML loading
  parser.py        ShowPlan -> immutable facts
  rules.py         deterministic findings and thresholds
  report.py        text / JSON / Markdown renderers
  compare.py       baseline-to-candidate comparison
  demo/            bundled synthetic plans and demo builder
tests/             unit, property-based and installed-CLI tests
docs/              rule catalog, demo walkthrough, EES evidence
```

## Limitations

- Static estimate analysis only. The tool does not execute SQL, connect to SQL Server, create indexes, or validate query semantics.
- ShowPlan XML only. Query Store DMVs, Extended Events, and live plan caches are out of scope.
- Missing-index DDL is a starting point. Review write cost, existing indexes, filtered predicates, and included columns before deploying it.
- Cardinality checks need actual rows (`ActualRows` or `RunTimeInformation`). Estimated-only plans skip them.
- Cardinality is compared like for like: observed rows **per execution** against the per-execution `EstimateRows`. The divisor is summed `ActualExecutions`, or 1 when every thread ran the operator once. This avoids false positives on the inner side of a nested loop and on parallel scans.
- The cardinality check looks only at leaf operators. A join that estimates 10 rows and returns 500,000 is not flagged; inspect join operators separately.
- Scan size uses rows read, not output rows: `ActualRowsRead`, else `EstimatedRowsRead`, else `TableCardinality`, else `EstimateRows`.
- Comments, numeric/hex literals, and money literals are redacted along with string literals. Redaction is pattern based, not a SQL parser: it handles `'...'`, `N'...'`, integers, decimals, `0x` hex, money literals with currency signs and optional signs/separators, `--` comments, nested `/* ... */` comments, double-quoted literals when `QUOTED_IDENTIFIER` is off, and whole parameter values, but it can miss other forms. Treat reports as sensitive and review them before sharing outside the team.
- Cardinality mismatch and parameter sensitivity are heuristics, not proof of parameter sniffing.
- Unknown or vendor-specific warnings become low-severity `plan-warning` findings.
- Very large plans are truncated by the configured ceilings; this is not a full graphical plan explorer.
- UTF-8 and UTF-16 ShowPlan XML are accepted; malformed and non-finite numeric attributes are treated as missing rather than guessed.

## License

MIT. See [LICENSE](https://github.com/Vision1224/sql-optimizer-toolkit/blob/main/LICENSE).
