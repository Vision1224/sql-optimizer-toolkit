"""ShowPlan XML parser producing immutable plan facts."""

from __future__ import annotations

import hashlib
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from .model import (
    MissingIndex,
    OperatorInfo,
    ParameterInfo,
    ParsedPlan,
    StatementInfo,
    WarningInfo,
)
from .util import REDACTION_MARKER, quote_ident, redact_literals, strip_ident, truncate
from .xmlsafe import PlanError, XmlLimits, load_plan_xml, local_name

_MAX_EXPRESSIONS = 10
_MAX_EXPRESSION_CHARS = 1_000
_STATEMENT_TAGS = ("StmtSimple", "StmtCond", "StmtCursor", "StmtReceive")
_BOOLEAN_WARNING_ATTRS = frozenset(
    {"NoJoinPredicate", "SpatialGuess", "UnmatchedIndexes", "FullUpdateForOnlineIndexBuild"}
)


@dataclass(frozen=True, slots=True)
class ParseLimits:
    xml: XmlLimits = field(default_factory=XmlLimits)
    max_operators: int = 20_000
    max_statements: int = 1_000
    max_text_chars: int = 4_000

    def __post_init__(self) -> None:
        for name in ("max_operators", "max_statements", "max_text_chars"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")


def _children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in element if local_name(child.tag) == name]


def _first_child(element: ET.Element, name: str) -> ET.Element | None:
    for child in element:
        if local_name(child.tag) == name:
            return child
    return None


def _descendants(element: ET.Element, name: str) -> list[ET.Element]:
    return [node for node in element.iter() if local_name(node.tag) == name]


def _child_relops(rel: ET.Element) -> int:
    """Count direct child RelOps under either layout.

    Real plans nest children inside the operator element (``Sort/RelOp``), while
    the older sample form puts them beside it. RelOps below a child are not
    counted here.
    """
    count = 0
    stack = list(rel)
    while stack:
        node = stack.pop()
        if local_name(node.tag) == "RelOp":
            count += 1
            continue
        stack.extend(node)
    return count


def _own_descendants(element: ET.Element, name: str) -> list[ET.Element]:
    """Descendants that do not belong to a nested RelOp subtree, in document order."""
    found: list[ET.Element] = []
    stack = list(reversed(list(element)))
    while stack:
        node = stack.pop()
        if local_name(node.tag) == "RelOp":
            continue
        if local_name(node.tag) == name:
            found.append(node)
        stack.extend(reversed(list(node)))
    return found


def _attr_str(element: ET.Element, name: str, default: str | None = None) -> str | None:
    value = element.get(name)
    return default if value is None else value


def _attr_float(element: ET.Element, name: str, default: float | None = None) -> float | None:
    raw = element.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if math.isfinite(value) else default


def _attr_int(element: ET.Element, name: str, default: int | None = None) -> int | None:
    raw = element.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _attr_bool(element: ET.Element, name: str) -> bool:
    raw = (element.get(name) or "").strip().lower()
    return raw in {"1", "true", "yes"}


def _run_time_totals(
    rel: ET.Element,
) -> tuple[float | None, float | None, float | None, float | None]:
    container = _first_child(rel, "RunTimeInformation")
    if container is None:
        return None, None, None, None
    rows = 0.0
    executions = 0.0
    rows_read = 0.0
    max_executions: float | None = None
    found = False
    found_read = False
    for counter in _children(container, "RunTimeCountersPerThread"):
        found = True
        rows += _attr_float(counter, "ActualRows", 0.0) or 0.0
        per_thread = _attr_float(counter, "ActualExecutions", 0.0) or 0.0
        executions += per_thread
        max_executions = max(max_executions or 0.0, per_thread)
        read = _attr_float(counter, "ActualRowsRead")
        if read is not None:
            found_read = True
            rows_read += read
    if not found:
        return None, None, None, None
    return rows, executions, (rows_read if found_read else None), max_executions


def _actuals(
    rel: ET.Element,
) -> tuple[float | None, float | None, float | None, float | None]:
    actual_rows = _attr_float(rel, "ActualRows")
    actual_executions = _attr_float(rel, "ActualExecutions")
    actual_rows_read = _attr_float(rel, "ActualRowsRead")
    max_executions = actual_executions
    if actual_rows is None or actual_executions is None or actual_rows_read is None:
        rows, executions, rows_read, thread_executions = _run_time_totals(rel)
        if actual_rows is None:
            actual_rows = rows
        if actual_executions is None:
            actual_executions = executions
        if actual_rows_read is None:
            actual_rows_read = rows_read
        if thread_executions is not None:
            max_executions = thread_executions
    return actual_rows, actual_executions, actual_rows_read, max_executions


def _truthy(raw: str | None) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes"}


def _redact_value(
    value: str,
    redact: bool,
    *,
    quoted_identifier: bool = True,
    redact_numbers: bool = False,
) -> str:
    if not redact:
        return value
    return redact_literals(
        value,
        quoted_identifier=quoted_identifier,
        redact_numbers=redact_numbers,
    )


def _statement_quoted_identifier(statement: ET.Element) -> bool:
    """``QUOTED_IDENTIFIER`` defaults to true when the plan does not say."""
    options = _first_child(statement, "StatementSetOptions")
    if options is None:
        return True
    raw = options.get("QUOTED_IDENTIFIER")
    return True if raw is None else _truthy(raw)


def _redact_parameter(value: str | None, redact: bool) -> str | None:
    if value is None:
        return None
    return REDACTION_MARKER if redact else value


def _is_lookup(rel: ET.Element) -> bool:
    for container_name in ("IndexScan", "TableScan"):
        container = _first_child(rel, container_name)
        if container is not None and _attr_bool(container, "Lookup"):
            return True
    return False


def _udf_functions(rel: ET.Element) -> tuple[str, ...]:
    values: list[str] = []
    for node in _own_descendants(rel, "UserDefinedFunction"):
        name = _attr_str(node, "FunctionName")
        if name and name not in values:
            values.append(name)
    return tuple(values)


def _statement_query_plans(element: ET.Element) -> list[ET.Element]:
    """Query plans owned by a statement element.

    ``StmtCond`` keeps its condition plan in ``Condition`` and the branch
    statements are visited as their own statements. Cursor and receive
    statements keep plans under one or more ``Operation`` elements.
    """
    tag = local_name(element.tag)
    if tag == "StmtSimple":
        plan = _first_child(element, "QueryPlan")
        return [plan] if plan is not None else []
    if tag == "StmtCond":
        condition = _first_child(element, "Condition")
        plan = _first_child(condition, "QueryPlan") if condition is not None else None
        return [plan] if plan is not None else []
    if tag in ("StmtCursor", "StmtReceive"):
        container = _first_child(element, "CursorPlan" if tag == "StmtCursor" else "ReceivePlan")
        if container is None:
            return []
        plans: list[ET.Element] = []
        for operation in _children(container, "Operation"):
            plan = _first_child(operation, "QueryPlan")
            if plan is not None:
                plans.append(plan)
        return plans
    return []


def _object_reference(rel: ET.Element) -> tuple[str | None, str | None]:
    for container_name in ("IndexScan", "TableScan", "Object", "Update", "Delete", "Insert"):
        container = _first_child(rel, container_name)
        if container is None:
            continue
        obj = container if container_name == "Object" else _first_child(container, "Object")
        if obj is None:
            obj = next((node for node in container.iter() if local_name(node.tag) == "Object"), None)
        if obj is None:
            continue
        parts = [
            strip_ident(obj.get("Database")),
            strip_ident(obj.get("Schema")),
            strip_ident(obj.get("Table")),
        ]
        object_name = ".".join(part for part in parts if part) or None
        index_name = strip_ident(obj.get("Index")) or None
        return object_name, index_name
    return None, None


def _expressions(
    rel: ET.Element, redact: bool = True, *, quoted_identifier: bool = True
) -> tuple[str, ...]:
    seen: set[str] = set()
    values: list[str] = []
    for scalar in _own_descendants(rel, "ScalarOperator"):
        raw = _attr_str(scalar, "ScalarString")
        if not raw:
            continue
        text = truncate(
            _redact_value(
                raw.strip(),
                redact,
                quoted_identifier=quoted_identifier,
                redact_numbers=True,
            ),
            _MAX_EXPRESSION_CHARS,
        )
        if text and text not in seen:
            seen.add(text)
            values.append(text)
        if len(values) >= _MAX_EXPRESSIONS:
            break
    return tuple(values)


def _build_ddl(
    database: str,
    schema: str,
    table: str,
    equality: tuple[str, ...],
    inequality: tuple[str, ...],
    include: tuple[str, ...],
) -> str:
    key_columns = (*equality, *inequality)
    if not key_columns or not table:
        return ""
    table_ref = ".".join(quote_ident(part) for part in (database, schema, table) if part)
    digest = hashlib.sha1(
        "|".join([database, schema, table, *equality, "#", *inequality, "#", *include]).encode("utf-8")
    ).hexdigest()[:8]
    safe_table = re.sub(r"[^A-Za-z0-9_]+", "_", table)[:40] or "table"
    index_name = f"IX_{safe_table}_{digest}"
    columns = ", ".join(quote_ident(column) for column in key_columns)
    ddl = f"CREATE NONCLUSTERED INDEX {quote_ident(index_name)} ON {table_ref} ({columns})"
    if include:
        ddl += f" INCLUDE ({', '.join(quote_ident(column) for column in include)})"
    return ddl + ";"


def _missing_indexes(query_plan: ET.Element) -> tuple[MissingIndex, ...]:
    found: dict[tuple[object, ...], MissingIndex] = {}
    for group in _descendants(query_plan, "MissingIndexGroup"):
        impact = _attr_float(group, "Impact", 0.0) or 0.0
        for element in _children(group, "MissingIndex"):
            database = strip_ident(_attr_str(element, "Database"))
            schema = strip_ident(_attr_str(element, "Schema"))
            table = strip_ident(_attr_str(element, "Table"))
            equality: list[str] = []
            inequality: list[str] = []
            include: list[str] = []
            for column_group in _children(element, "ColumnGroup"):
                usage = (_attr_str(column_group, "Usage", "") or "").upper()
                columns = tuple(
                    strip_ident(_attr_str(column, "Name"))
                    for column in _children(column_group, "Column")
                    if strip_ident(_attr_str(column, "Name"))
                )
                if usage == "EQUALITY":
                    equality.extend(columns)
                elif usage == "INEQUALITY":
                    inequality.extend(columns)
                elif usage == "INCLUDE":
                    include.extend(columns)
            key = (database, schema, table, tuple(equality), tuple(inequality), tuple(include))
            candidate = MissingIndex(
                impact=impact,
                database=database,
                schema=schema,
                table=table,
                equality_columns=tuple(equality),
                inequality_columns=tuple(inequality),
                include_columns=tuple(include),
                ddl=_build_ddl(database, schema, table, tuple(equality), tuple(inequality), tuple(include)),
            )
            existing = found.get(key)
            if existing is None or candidate.impact > existing.impact:
                found[key] = candidate
    return tuple(sorted(found.values(), key=lambda item: (-item.impact, item.database, item.schema, item.table)))


def _parameters(query_plan: ET.Element, statement_id: int, *, redact: bool) -> list[ParameterInfo]:
    found: dict[tuple[object, ...], ParameterInfo] = {}
    for column in _descendants(query_plan, "ColumnReference"):
        data_type = _attr_str(column, "ParameterDataType")
        if not data_type:
            continue
        name = _attr_str(column, "Column", "") or ""
        compiled = _redact_parameter(_attr_str(column, "ParameterCompiledValue"), redact)
        runtime = _redact_parameter(_attr_str(column, "ParameterRuntimeValue"), redact)
        key = (name, data_type, compiled, runtime)
        found[key] = ParameterInfo(
            statement_id=statement_id,
            name=name,
            data_type=data_type,
            compiled_value=compiled,
            runtime_value=runtime,
        )
    return sorted(
        found.values(),
        key=lambda item: (
            item.name,
            item.data_type or "",
            item.compiled_value or "",
            item.runtime_value or "",
        ),
    )


def _warnings(
    query_plan: ET.Element,
    statement_id: int,
    *,
    redact: bool,
    quoted_identifier: bool = True,
) -> list[WarningInfo]:
    found: dict[tuple[object, ...], WarningInfo] = {}
    containers: list[tuple[ET.Element, int | None]] = []
    for rel in _descendants(query_plan, "RelOp"):
        node_id = _attr_int(rel, "NodeId")
        for container in _children(rel, "Warnings"):
            containers.append((container, node_id))
    for container in _children(query_plan, "Warnings"):
        containers.append((container, None))

    def add(node_id: int | None, kind: str, attributes: dict[str, str]) -> None:
        key = (node_id, kind, tuple(sorted(attributes.items())))
        found[key] = WarningInfo(
            statement_id=statement_id,
            node_id=node_id,
            kind=kind,
            attributes=attributes,
        )

    for container, node_id in containers:
        # Real plans put NoJoinPredicate (and a few others) on the element.
        for name, value in sorted(container.attrib.items()):
            if name in _BOOLEAN_WARNING_ATTRS and _truthy(value):
                add(node_id, name, {name: value})
        # Warning elements are direct children; only ColumnsWithNoStatistics nests
        # ColumnReference children, which must not become warnings of their own.
        for node in list(container):
            kind = local_name(node.tag)
            attributes = {
                key: _redact_value(
                    value,
                    redact,
                    quoted_identifier=quoted_identifier,
                    redact_numbers=kind == "PlanAffectingConvert",
                )
                for key, value in sorted(node.attrib.items())
            }
            add(node_id, kind, attributes)

    # Query-plan level <UnmatchedIndexes> is a sibling of <Warnings>, not a warning.
    for container in _children(query_plan, "UnmatchedIndexes"):
        for obj in _descendants(container, "Object"):
            attributes = {
                key: _redact_value(value, redact, quoted_identifier=quoted_identifier)
                for key, value in sorted(obj.attrib.items())
                if value
            }
            add(None, "UnmatchedIndexes", attributes)
    return list(found.values())


def parse_plan(
    source: str | bytes,
    *,
    limits: ParseLimits | None = None,
    source_name: str | None = None,
    redact_literals: bool = True,
) -> ParsedPlan:
    """Parse a ShowPlan XML document into bounded, deterministic facts.

    ``redact_literals`` replaces comments, string and numeric literals,
    double-quoted literals (when the statement's ``QUOTED_IDENTIFIER`` is off),
    and parameter values with a fixed marker at parse time, so no later report
    or comparison can leak them.
    """
    active = limits or ParseLimits()
    root, detected_name = load_plan_xml(source, limits=active.xml, source_name=source_name)

    statement_elements = [
        element for element in root.iter() if local_name(element.tag) in _STATEMENT_TAGS
    ]
    if not statement_elements:
        raise PlanError("no_statements", "plan contains no supported statements")
    truncated = False
    if len(statement_elements) > active.max_statements:
        statement_elements = statement_elements[: active.max_statements]
        truncated = True

    statements: list[StatementInfo] = []
    operators: list[OperatorInfo] = []
    warnings: list[WarningInfo] = []
    missing_indexes: list[MissingIndex] = []
    parameters: list[ParameterInfo] = []
    max_dop: int | None = None

    for index, statement_element in enumerate(statement_elements, start=1):
        statement_id = _attr_int(statement_element, "StatementId", index) or index
        statement_cost = _attr_float(statement_element, "StatementSubTreeCost", 0.0) or 0.0
        quoted_identifier = _statement_quoted_identifier(statement_element)
        raw_text = _attr_str(statement_element, "StatementText", "") or ""
        statement_text = truncate(
            _redact_value(
                raw_text,
                redact_literals,
                quoted_identifier=quoted_identifier,
                redact_numbers=True,
            ),
            active.max_text_chars,
        )
        operator_start = len(operators)
        stop_operators = False

        for query_plan in _statement_query_plans(statement_element):
            dop = _attr_int(query_plan, "DegreeOfParallelism")
            if dop is not None:
                max_dop = dop if max_dop is None else max(max_dop, dop)
            parameters.extend(_parameters(query_plan, statement_id, redact=redact_literals))
            missing_indexes.extend(_missing_indexes(query_plan))
            warnings.extend(
                _warnings(
                    query_plan,
                    statement_id,
                    redact=redact_literals,
                    quoted_identifier=quoted_identifier,
                )
            )

            for rel in _descendants(query_plan, "RelOp"):
                if len(operators) >= active.max_operators:
                    truncated = True
                    stop_operators = True
                    break
                subtree_cost = _attr_float(rel, "EstimatedTotalSubtreeCost")
                cost_percent = None
                if subtree_cost is not None and statement_cost > 0:
                    cost_percent = (subtree_cost / statement_cost) * 100.0
                actual_rows, actual_executions, actual_rows_read, max_executions = _actuals(rel)
                object_name, index_name = _object_reference(rel)
                operators.append(
                    OperatorInfo(
                        statement_id=statement_id,
                        node_id=_attr_int(rel, "NodeId", 0) or 0,
                        physical_op=_attr_str(rel, "PhysicalOp", "Unknown") or "Unknown",
                        logical_op=_attr_str(rel, "LogicalOp", "Unknown") or "Unknown",
                        estimated_rows=_attr_float(rel, "EstimateRows"),
                        estimated_subtree_cost=subtree_cost,
                        estimate_cpu=_attr_float(rel, "EstimateCPU"),
                        estimate_io=_attr_float(rel, "EstimateIO"),
                        avg_row_size=_attr_float(rel, "AvgRowSize"),
                        parallel=_attr_bool(rel, "Parallel"),
                        actual_rows=actual_rows,
                        actual_executions=actual_executions,
                        max_executions=max_executions,
                        cost_percent=cost_percent,
                        object_name=object_name,
                        index_name=index_name,
                        child_count=_child_relops(rel),
                        expressions=_expressions(
                            rel,
                            redact=redact_literals,
                            quoted_identifier=quoted_identifier,
                        ),
                        is_lookup=_is_lookup(rel),
                        estimated_rows_read=_attr_float(rel, "EstimatedRowsRead"),
                        table_cardinality=_attr_float(rel, "TableCardinality"),
                        actual_rows_read=actual_rows_read,
                        udf_functions=_udf_functions(rel),
                    )
                )
            if stop_operators:
                break

        statements.append(
            StatementInfo(
                statement_id=statement_id,
                text=statement_text,
                statement_type=_attr_str(statement_element, "StatementType"),
                estimated_cost=statement_cost,
                estimated_rows=_attr_float(statement_element, "StatementEstRows"),
                optimization_level=_attr_str(statement_element, "StatementOptmLevel"),
                early_abort_reason=_attr_str(statement_element, "StatementOptmEarlyAbortReason"),
                query_hash=_attr_str(statement_element, "QueryHash"),
                plan_hash=_attr_str(statement_element, "QueryPlanHash"),
                operator_count=len(operators) - operator_start,
            )
        )

    total_cost = sum(statement.estimated_cost for statement in statements)
    if total_cost <= 0 and operators:
        total_cost = max(operator.estimated_subtree_cost or 0.0 for operator in operators)

    deduped_missing: dict[tuple[object, ...], MissingIndex] = {}
    for item in missing_indexes:
        key = (
            item.database,
            item.schema,
            item.table,
            item.equality_columns,
            item.inequality_columns,
            item.include_columns,
        )
        existing = deduped_missing.get(key)
        if existing is None or item.impact > existing.impact:
            deduped_missing[key] = item

    deduped_parameters: dict[tuple[object, ...], ParameterInfo] = {}
    for item in parameters:
        deduped_parameters[
            (item.statement_id, item.name, item.data_type, item.compiled_value, item.runtime_value)
        ] = item

    deduped_warnings: dict[tuple[object, ...], WarningInfo] = {}
    for item in warnings:
        deduped_warnings[(item.statement_id, item.node_id, item.kind, tuple(item.attributes.items()))] = item

    return ParsedPlan(
        source=detected_name,
        statements=tuple(statements),
        operators=tuple(operators),
        warnings=tuple(
            sorted(deduped_warnings.values(), key=lambda item: (item.statement_id, item.node_id or -1, item.kind))
        ),
        missing_indexes=tuple(
            sorted(
                deduped_missing.values(),
                key=lambda item: (-item.impact, item.database, item.schema, item.table),
            )
        ),
        parameters=tuple(
            sorted(deduped_parameters.values(), key=lambda item: (item.statement_id, item.name, item.data_type or ""))
        ),
        degree_of_parallelism=max_dop,
        total_estimated_cost=total_cost,
        truncated=truncated,
        literals_redacted=redact_literals,
    )
