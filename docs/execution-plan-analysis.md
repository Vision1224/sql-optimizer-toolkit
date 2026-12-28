# Execution-plan analysis contract

This document describes what `sqlopt` reads, what it reports, and where the
guarantees stop.

## 1. Input

`sqlopt` accepts SQL Server ShowPlan XML (`.sqlplan`), the format produced by
SQL Server Management Studio, Azure Data Studio, Query Store, and
`SET STATISTICS XML ON`.

The root element must be `ShowPlanXML`. The real showplan namespace
(`http://schemas.microsoft.com/sqlserver/2004/07/showplan`) is optional. UTF-8
and UTF-16 bytes are accepted, including a UTF-16 file with a BOM.

Plans are read from `StmtSimple`, `StmtCond` (its `Condition` plan), `StmtCursor`
(its `CursorPlan/Operation` plans), and `StmtReceive` (its `ReceivePlan/Operation`
plans). Branch statements inside `StmtCond/Then` and `StmtCond/Else` are visited
as their own statements.

Loading is bounded and DTD-free:

| Limit | Default | Behavior |
| --- | ---: | --- |
| File bytes | 20 MiB | `plan_too_large` |
| XML elements | 200,000 | `plan_too_complex` |
| XML depth | 256 | `plan_too_deep` |
| Statements | 1,000 | Truncate, set `plan.truncated` |
| Operators | 20,000 | Truncate, set `plan.truncated` |
| Statement text | 4,000 chars | Stable truncation marker |

`<!DOCTYPE` and `<!ENTITY` are rejected with `unsafe_xml`. External entities
are never resolved.

## 2. Parsed facts

For each `StmtSimple`:

| Field | Source |
| --- | --- |
| `statement_id` | `StatementId` |
| `text` | `StatementText` |
| `statement_type` | `StatementType` |
| `estimated_cost` | `StatementSubTreeCost` |
| `estimated_rows` | `StatementEstRows` |
| `optimization_level` | `StatementOptmLevel` |
| `early_abort_reason` | `StatementOptmEarlyAbortReason` |
| `query_hash` | `QueryHash` |
| `plan_hash` | `QueryPlanHash` |

For each `RelOp`:

| Field | Source |
| --- | --- |
| `node_id` | `NodeId` |
| `physical_op` / `logical_op` | `PhysicalOp` / `LogicalOp` |
| `estimated_rows` | `EstimateRows` |
| `estimated_subtree_cost` | `EstimatedTotalSubtreeCost` |
| `estimate_cpu` / `estimate_io` | `EstimateCPU` / `EstimateIO` |
| `avg_row_size` | `AvgRowSize` |
| `parallel` | `Parallel` |
| `actual_rows` / `actual_executions` | `ActualRows` / `ActualExecutions`, or summed over all `RunTimeInformation/RunTimeCountersPerThread` (all threads) |
| `actual_rows_read` | `ActualRowsRead`, or summed over all `RunTimeCountersPerThread` |
| `estimated_rows_read` / `table_cardinality` | `EstimatedRowsRead` / `TableCardinality` |
| `is_lookup` | `IndexScan` or `TableScan` `Lookup="true"` |
| `udf_functions` | `FunctionName` on any `UserDefinedFunction` inside the operator |
| `object_name` / `index_name` | `Object` under `IndexScan`, `TableScan`, or `Update` |
| `cost_percent` | Subtree cost divided by statement cost |

Real plans nest child `RelOp` elements inside the operator element (for example
`Sort/RelOp`), while the older sample form places them beside it. `child_count`
counts the direct children under either layout, so a join is not mistaken for a
leaf operator.

`EstimateRows` is per execution, while `ActualRows` and `ActualExecutions` from
`RunTimeCountersPerThread` are summed over every execution and thread. The
cardinality rule therefore compares like with like: observed rows per execution
against `EstimateRows`. The divisor is the summed `ActualExecutions`, except when
every thread executed at most once. In that case the operator ran once in
parallel and `EstimateRows` is the total across threads, so the divisor is 1
instead of the degree of parallelism. The alternative (estimating total rows as
`EstimateRows * (EstimateRebinds + EstimateRewinds + 1)`) was rejected because a
nested-loop inner side can legitimately run far more times than the rebind
estimate while still returning the estimated rows per execution; comparing totals
would keep the false positive this rule is meant to avoid.

Warnings are read from `Warnings` containers, including nested details such as
`SortSpillDetails` and `HashSpillDetails`, and from boolean attributes on
`<Warnings>` itself (`NoJoinPredicate`, `SpatialGuess`, `UnmatchedIndexes`,
`FullUpdateForOnlineIndexBuild`). A query-plan level `<UnmatchedIndexes>` element
is also read. Missing indexes are read from
`MissingIndexes/MissingIndexGroup/MissingIndex`. Parameters are read from
`ColumnReference` elements with `ParameterDataType`.

Malformed numeric attributes are ignored (`None`), not guessed. A malformed XML
document or a non-ShowPlan root is an error, not a partial report. Files saved as
UTF-8 with a stale `encoding="utf-16"` declaration are retried as UTF-8 text;
the DTD/ENTITY ban, size limit, and depth limit still apply.

## 3. Finding catalog

Findings are deduplicated by `(code, statement_id, node_id, title)`, sorted by
severity, code, statement, node, and title, then capped by `--max-findings`.

| Code | Severity | Trigger | Recommendation |
| --- | --- | --- | --- |
| `no-join-predicate` | critical | `Warnings/@NoJoinPredicate="true"` (or the element form) | Add an explicit join predicate. |
| `missing-index` | high / medium / low | Missing-index impact ≥10 / ≥1 / <1 | Review the generated DDL. |
| `table-scan-large` | high | Scan rows read ≥ `--large-scan-rows` (`ActualRowsRead`, else `EstimatedRowsRead`, `TableCardinality`, `EstimateRows`) | Check predicates, statistics, and covering indexes. |
| `tempdb-spill` | high | Any spill warning | Reduce rows/row size and review memory grants. |
| `implicit-conversion` | high | `PlanAffectingConvert` or `CONVERT_IMPLICIT` | Align data types. |
| `memory-grant-warning` | high | `MemoryGrantWarning` (operator or plan level) | Review grant, row-size estimates, and concurrency. |
| `key-lookup-hot` | medium | `IndexScan`/`TableScan` `@Lookup="true"` or Key/RID lookup observes ≥ `--key-lookup-rows` | Add included columns to the seeking index. |
| `cardinality-mismatch` | medium | Leaf per-execution actual/estimate ratio ≥ `--cardinality-factor`, per-execution actual ≥ `--cardinality-min-actual` | Update statistics and test representative parameters. |
| `scalar-udf` | medium | `User Defined Function` operator or a `UserDefinedFunction` element in a Compute Scalar | Inline or rewrite as a set-based expression. |
| `unmatched-index` | medium | `Warnings/@UnmatchedIndexes` or a plan-level `UnmatchedIndexes` element | Check the filtered-index predicate. |
| `optimizer-timeout` | medium | `StatementOptmEarlyAbortReason=TimeOut` | Simplify the query or raise the optimization budget. |
| `optimizer-early-abort` | info / low | Other early-abort reasons | Review the reason. |
| `parameterized-plan` | info | Parameter compiled values present | Validate with representative values. |
| `cost-hotspot` | info | Operator ≥ `--hotspot-percent` of statement cost | Inspect this operator first. |
| `plan-wait` | low | `Wait` warning | Correlate with server wait statistics. |
| `plan-warning` | low | Any other warning | Review in SSMS. |

Thresholds are CLI flags, so a release gate can be stricter than the default
report:

```bash
sqlopt analyze plan.sqlplan \
  --large-scan-rows 50000 \
  --key-lookup-rows 5000 \
  --cardinality-factor 20 \
  --max-findings 50
```

## 4. Missing-index DDL

For each missing-index group, `sqlopt` emits:

```sql
CREATE NONCLUSTERED INDEX [IX_<table>_<hash>]
ON [database].[schema].[table] ([equality], [inequality])
INCLUDE ([include columns]);
```

The hash is derived from the database, schema, table, and column lists, so the
same input always produces the same name. Identifiers are bracket-quoted and
embedded `]` characters are escaped.

This is a suggestion, not a deployment. Review write amplification, existing
indexes, filtered predicates, and included-column width first.

## 5. Report schemas

`sqlopt.report/v1`:

```json
{
  "schema": "sqlopt.report/v1",
  "tool": {"name": "sql-optimizer-toolkit", "version": "0.1.0rc1"},
  "plan": {
    "source": "plan.sqlplan",
    "statement_count": 1,
    "operator_count": 4,
    "total_estimated_cost": 42.5,
    "degree_of_parallelism": 4,
    "metrics": {},
    "truncated": false,
    "literals_redacted": true
  },
  "statements": [],
  "operators": [],
  "operators_truncated": false,
  "findings": [],
  "findings_truncated": false,
  "summary": {"critical": 0, "high": 6, "medium": 2, "low": 0, "info": 2, "total": 10},
  "missing_indexes": [],
  "warnings": [],
  "parameters": [],
  "limits": {}
}
```

`sqlopt.comparison/v1` contains baseline/candidate costs, the percentage delta,
a verdict (`improved`, `regressed`, or `unchanged`), and per-metric changes.

`sqlopt.demo/v1` contains the bundled plan names, baseline/candidate summaries,
the comparison, a SHA-256 over the canonical reports, `deterministic`, and
`verified`.

All JSON is emitted with sorted keys, fixed float precision, UTF-8, and no
non-finite numbers.

## 6. Determinism

- Inputs are parsed in document order.
- Findings are sorted by severity rank, code, statement, node, and title.
- Operators are sorted by descending subtree cost, then statement and node.
- Missing indexes are sorted by descending impact, then table.
- Floats are rounded before serialization (`6` decimals for costs, `2` for
  percentages).
- No wall clock, locale, random value, or filesystem order is consulted.
- The demo rebuilds its reports and compares the canonical SHA-256.

## 7. Privacy

Execution plans can contain:

- `StatementText` with literals, comments, or business logic;
- `ScalarOperator/@ScalarString` and `PlanAffectingConvert/@Expression`, which
  can also contain literals and comments;
- `ParameterCompiledValue` / `ParameterRuntimeValue`;
- object and index names that reveal schema design.

By default `sqlopt` redacts string and Unicode string literals (`'...'` and
`N'...'`), numeric and `0x` hex literals, money literals with currency signs,
`--` line comments, and nested `/* ... */` block comments in statement text,
scalar expressions, and warning expressions. It also replaces compiled and
runtime parameter values with the fixed marker `[redacted]`. When the
statement's `StatementSetOptions` has `QUOTED_IDENTIFIER="false"`,
double-quoted values are treated as literals and redacted; double-quoted
identifiers are kept when the option is true or absent.
The report records `plan.literals_redacted`. This applies to every output format
(`text`, `json`, `markdown`), to comparisons, and to the demo.

`--show-literals` opts out for local debugging, for example:

```bash
sqlopt analyze plan.sqlplan --show-literals
```

Redaction is pattern based, not a SQL parser. It handles ordinary literals,
`N'...'` literals, integers, decimals, `0x` hex, money literals with currency
signs and optional signs/separators, doubled quotes, bracket identifiers, and
nested comments, but it can miss other forms. Digits inside identifiers,
parameter names, and bracketed names are kept. An unclosed bracket
or double quote switches the rest of the text to literal redaction, so a
malformed quote cannot hide later values. Identifiers are not redacted. Object
and index names still reveal schema design. Treat reports as sensitive and
review them before sharing outside the team.

## 8. Extending

Rules live in `sql_optimizer_toolkit/rules.py` and receive the immutable
`ParsedPlan`. A new rule returns `Finding` objects and is added to `analyze()`.
Parsers should not duplicate redaction, truncation, sorting, or serialization;
those guarantees live in the parser/report layers.

New thresholds belong in `RuleConfig` and in the CLI's analysis arguments.
New report fields belong in `build_report` and must be covered by a determinism
test.
