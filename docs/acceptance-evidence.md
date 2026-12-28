# EES acceptance evidence — OH16

This document records the exact revisions, commands, and observed outputs used
to accept the SQL Optimizer Toolkit release candidate.

## Baseline gate

OH16 begins after OH10 and earlier acceptance gates. At the start of this
assignment the repository contained one commit and one tracked file:

```text
$ git log --oneline dc66546
dc66546 Initial commit

$ git ls-tree --name-only dc66546
README.md
```

There was no OH10 branch, tag, pull request, release, workflow, issue, or
artifact in the repository (`branches`, `pulls`, `tags`, `releases`,
`issues`, and `actions/workflows` API responses were empty). Ownership was
therefore treated as released, and this branch establishes the release
baseline. Recording the check keeps the gate auditable instead of assumed.

## Exact release-candidate revision

| Item | Value |
| --- | --- |
| Branch | `feat/oh16-release-readiness` |
| Baseline commit | `dc66546` (`Initial commit`) |
| Release-candidate tag | `v0.1.0rc1` |
| Package version | `0.1.0rc1` |
| Resolve the exact RC commit | `git rev-parse v0.1.0rc1^{commit}` |

The tag points at the commit that contains this evidence file. The final
delivery message repeats the resolved SHA so the revision is unambiguous even
outside the repository.

## Environment

```text
Python 3.13.15
pytest 9.2.0
ruff 0.17.8
setuptools 84.2.1
hypothesis 6.179.0
```

The package has no runtime dependencies. `pytest`, `hypothesis`, `ruff`, and
`setuptools` are development/build tools only.

## 1. Regression suite

```text
$ python3 -m pytest
........................................................................ [ 37%]
........................................................................ [ 75%]
..............................................                           [100%]
190 passed (about 8.8s on the verification host)
```

| Area | Tests | Boundary exercised |
| --- | ---: | --- |
| XML safety and bounds | 13 | DTD/ENTITY rejection, size/depth/element ceilings, root validation |
| Parser | 15 | statements, operators, warnings, missing indexes, actual rows, truncation |
| Real-format ShowPlan | 44 | Warnings attributes, `IndexScan Lookup`, per-execution cardinality, `UserDefinedFunction`, rows read, literal/numeric/money/comment redaction, `QUOTED_IDENTIFIER`, unclosed quotes, non-finite numerics, UTF-16 BOM, UTF-8 files, mislabeled encoding declarations, plan-level warnings, multi-thread counters, `StmtCond`/`StmtCursor` |
| Rules | 15 | every rule family, thresholds, deduplication, ordering, metrics |
| Reports | 7 | JSON schema, text, Markdown, top-N, determinism |
| Comparison | 7 | improved/regressed/unchanged, findings total, zero threshold, rendering |
| CLI | 13 | exit codes, formats, gates, malformed input, output files |
| Demo | 5 | self-verification, checksum, byte determinism, bundled plans |
| Packaging metadata | 6 | version, entry point, package data, no runtime deps |
| Public plan fixtures | 32 | published-plan format, redaction, delegation, installation boundaries |
| Redaction test kit | 16 | literal, numeric, money, comment, parameter, CLI and refusal cases |
| Utilities | 6 | truncation, identifier quoting/escaping, float formatting |
| Property-based | 6 | generated plans/fragments, exact fields/counts/changes/redacted text |
| Installed CLI | 5 | real venv install, console script, package data from unrelated cwd |

There were no pre-existing tests to reuse. To avoid equivalent repeated checks,
each behavior is asserted at the layer that owns it: XML safety at the loader,
field extraction at the parser, thresholds at the rules, serialization at the
report layer, process behavior at the CLI, and installation at the installed-CLI
fixture. Cross-layer duplication is limited to one end-to-end demo assertion.

## 2. Static checks

```text
$ python3 -m ruff check sql_optimizer_toolkit tests
All checks passed!
```

## 3. Synthetic execution-plan analysis

The bundled plans are synthetic and contain no production or customer data:

| Plan | Purpose |
| --- | --- |
| `orders_baseline.sqlplan` | Real-format plan with the showplan namespace and `RunTimeInformation` counters spread over four threads: parallel sort spill, large scans, missing index, implicit conversion, excessive memory grant, cardinality mismatch, optimizer timeout. |
| `orders_optimized.sqlplan` | Seek-based candidate with no high-severity findings. |
| `checkout_actual.sqlplan` | Sample-form actual plan with a hot key lookup and two genuine per-execution cardinality mismatches. |

Baseline analysis:

```text
$ python3 -m sql_optimizer_toolkit analyze \
    sql_optimizer_toolkit/demo/plans/orders_baseline.sqlplan
SQL Optimizer Toolkit 0.1.0rc1 - execution plan report
Plan: sql_optimizer_toolkit/demo/plans/orders_baseline.sqlplan
Statements: 1   Operators: 4   Estimated cost: 42.500000   Max DOP: 4
Findings: 6 high, 2 medium, 2 info
```

The report includes:

```text
[HIGH] missing-index - Missing index on SalesDB.Sales.Orders
    Recommendation: CREATE NONCLUSTERED INDEX [IX_Orders_43ea1782] ON
    [SalesDB].[Sales].[Orders] ([CustomerEmail], [OrderDate])
    INCLUDE ([CustomerId], [TotalDue]);
[HIGH] tempdb-spill - Operator spills to tempdb
[HIGH] implicit-conversion - Implicit conversion can block index seeks
[MEDIUM] cardinality-mismatch - Cardinality estimate off by 100.0x
```

The cardinality finding compares rows per execution, for example
`Clustered Index Scan estimated 500000 rows per execution but observed 5000 per
execution (5000 over 1 executions)`.

Actual-plan analysis:

```text
$ python3 -m sql_optimizer_toolkit analyze \
    sql_optimizer_toolkit/demo/plans/checkout_actual.sqlplan
```

This produces `key-lookup-hot`, two `cardinality-mismatch` findings, a
`cost-hotspot`, and a `parameterized-plan` finding.

## 4. Recruiter-friendly demonstration

```text
$ python3 -m sql_optimizer_toolkit demo --format json
```

Observed manifest fields:

```text
schema:       sqlopt.demo/v1
verdict:      improved
delta:        -92.47%
baseline:     cost=42.5, 6 high, 2 medium, 2 info
candidate:    cost=3.2, 0 high, 0 medium, 2 info
sha256:       320665afbecb529d4eff757b8e8b7b5bba6bade26e4f9582f2584e8c276adc52
deterministic: true
verified:      true
```

The SHA-256 is computed over the canonical baseline report, candidate report,
and comparison. Repeating the command produces the same bytes:

```text
$ python3 -m sql_optimizer_toolkit demo --format json | sha256sum
$ python3 -m sql_optimizer_toolkit demo --format json | sha256sum
```

Both runs produce identical output. `docs/demo.md` is generated with
`./scripts/demo.sh > docs/demo.md` and contains the full Markdown walkthrough.

## 5. Clean installation

```text
$ ./scripts/verify-install.sh
sqlopt 0.1.0rc1
installed demo verified: 320665afbecb529d
installed analyze OK: 6 high findings
clean install OK
```

The script creates a temporary virtual environment, installs the package with
`pip install --no-deps --no-build-isolation .`, and runs the installed
`sqlopt` console script. The demo runs from the repository root; the installed
CLI tests additionally run the console script from an unrelated temporary
working directory to prove that the demo plans are packaged resources rather
than source-tree fixtures.

## 6. Safety properties

| Property | Evidence |
| --- | --- |
| No database connection or SQL execution | No driver dependency; CLI only reads files; `README.md` and report footer state the scope. |
| DTD/ENTITY rejected | `xmlsafe.load_plan_xml`; `tests/test_xmlsafe.py`; error code `unsafe_xml`. |
| Bounded file, elements, depth | `XmlLimits`; tests for `plan_too_large`, `plan_too_complex`, `plan_too_deep`. |
| Bounded statements, operators, text, findings | `ParseLimits`, `RuleConfig.max_findings`; truncation tests. |
| Unknown warnings are not dropped | `plan-warning` rule; `tests/test_rules.py`. |
| Literals, numbers, money, comments, and parameter values do not leak | Parser redacts `'...'`/`N'...'`, integer/decimal/`0x` hex literals, money literals with currency signs, `--` and nested `/* ... */` comments, double-quoted literals when `QUOTED_IDENTIFIER` is off, and parameter values with `[redacted]`; unclosed brackets/quotes fall back to redacting the rest; `--show-literals` opts out; `tests/test_real_showplan.py` checks text, JSON, Markdown, CLI, UTF-8, UTF-16, and demo. |
| Deterministic output | Sorted findings/operators/keys; fixed float formatting; demo SHA-256 rebuilt and compared. |
| Installed CLI is really installed | `tests/test_installed_cli.py` session fixture builds a venv and runs `bin/sqlopt`. |
| Synthetic fixtures only | `orders_*` and `checkout_actual` plans use invented names and values. |
| No publication or spending | The real-format remediation is delivered on `openhands/real-showplan-format`; no pull request, release, package upload, or paid service was used. |

## 7. EES mapping

| EES dimension | Delivered artifact |
| --- | --- |
| Exactness | Baseline commit `dc66546`, tag `v0.1.0rc1`, exact commands and observed output in this file. |
| Evidence | 133 passing tests, lint clean, installed-CLI transcript, demo SHA-256, clean-install transcript. |
| Safety | Offline static analysis, DTD-free bounded parser, deterministic output, synthetic-only plans, documented privacy limits. |

## 8. Limitations

Documented in [README.md](../README.md#limitations) and
[execution-plan-analysis.md](execution-plan-analysis.md). The short version:
static estimates only; ShowPlan XML only; missing-index DDL is advisory;
cardinality is compared per execution and remains a heuristic; large plans are
truncated; comments, numeric literals, and money literals are redacted along
with strings, but redaction is pattern based, so identifiers and unusual forms
can still leak and reports must be reviewed before external sharing.
