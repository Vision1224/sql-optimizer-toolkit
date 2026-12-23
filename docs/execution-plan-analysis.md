# Execution-plan analysis contract

This document describes what `sqlopt` reads, what it reports, and where the
guarantees stop.

## 1. Input

`sqlopt` accepts SQL Server ShowPlan XML (`.sqlplan`), the format produced by
SQL Server Management Studio, Azure Data Studio, Query Store, and
`SET STATISTICS XML ON`.

The root element must be `ShowPlanXML`. The namespace is optional. UTF-8 and
UTF-16 bytes are accepted.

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
| `actual_rows` / `actual_executions` | `ActualRows` / `ActualExecutions`, or summed `RunTimeCountersPerThread` |
| `object_name` / `index_name` | `Object` under `IndexScan`, `TableScan`, or `Update` |
| `cost_percent` | Subtree cost divided by statement cost |

Warnings are read from `Warnings` containers, including nested details such as
`SortSpillDetails` and `HashSpillDetails`. Missing indexes are read from
`MissingIndexes/MissingIndexGroup/MissingIndex`. Parameters are read from
`ColumnReference` elements with `ParameterDataType`.

Malformed numeric attributes are ignored (`None`), not guessed. A malformed XML
document or a non-ShowPlan root is an error, not a partial report.

## 3. Finding catalog

Findings are deduplicated by `(code, statement_id, node_id, title)`, sorted by
severity, code, statement, node, and title, then capped by `--max-findings`.

| Code | Severity | Trigger | Recommendation |
| --- | --- | --- | --- |
| `no-join-predicate` | critical | `NoJoinPredicate` warning | Add an explicit join predicate. |
| `missing-index` | high / medium / low | Missing-index impact ≥10 / ≥1 / <1 | Review the generated DDL. |
| `table-scan-large` | high | Scan operator estimates ≥ `--large-scan-rows` | Check predicates, statistics, and covering indexes. |
| `tempdb-spill` | high | Any spill warning | Reduce rows/row size and review memory grants. |
| `implicit-conversion` | high | `PlanAffectingConvert` or `CONVERT_IMPLICIT` | Align data types. |
| `memory-grant-warning` | high | `MemoryGrantWarning` | Review grant, row-size estimates, and concurrency. |
| `key-lookup-hot` | medium | Key/RID lookup observes ≥ `--key-lookup-rows` | Add included columns to the seeking index. |
| `cardinality-mismatch` | medium | Leaf actual/estimate ratio ≥ `--cardinality-factor`, actual ≥ `--cardinality-min-actual` | Update statistics and test representative parameters. |
| `scalar-udf` | medium | `User Defined Function` operator | Inline or rewrite as a set-based expression. |
| `unmatched-index` | medium | `UnmatchedIndexes` warning | Check the filtered-index predicate. |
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
    "truncated": false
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

- `StatementText` with literals or business logic;
- `ParameterCompiledValue` / `ParameterRuntimeValue`;
- object and index names that reveal schema design.

`sqlopt` does not redact these values. Treat reports as sensitive. For external
sharing, prefer synthetic plans (as in `sqlopt demo`) or redact the plan text
before analysis. This limitation is deliberate: automatic redaction of SQL
text can hide the predicate that caused the finding.

## 8. Extending

Rules live in `sql_optimizer_toolkit/rules.py` and receive the immutable
`ParsedPlan`. A new rule returns `Finding` objects and is added to `analyze()`.
Parsers should not duplicate redaction, truncation, sorting, or serialization;
those guarantees live in the parser/report layers.

New thresholds belong in `RuleConfig` and in the CLI's analysis arguments.
New report fields belong in `build_report` and must be covered by a determinism
test.
