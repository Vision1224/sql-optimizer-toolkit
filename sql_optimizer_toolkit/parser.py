"""ShowPlan XML parser producing immutable plan facts."""

from __future__ import annotations

import hashlib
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
from .util import quote_ident, strip_ident, truncate
from .xmlsafe import PlanError, XmlLimits, load_plan_xml, local_name

_MAX_EXPRESSIONS = 10
_MAX_EXPRESSION_CHARS = 1_000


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
        return float(raw)
    except ValueError:
        return default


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


def _run_time_totals(rel: ET.Element) -> tuple[float | None, float | None]:
    container = _first_child(rel, "RunTimeInformation")
    if container is None:
        return None, None
    rows = 0.0
    executions = 0.0
    found = False
    for counter in _children(container, "RunTimeCountersPerThread"):
        found = True
        rows += _attr_float(counter, "ActualRows", 0.0) or 0.0
        executions += _attr_float(counter, "ActualExecutions", 0.0) or 0.0
    if not found:
        return None, None
    return rows, executions


def _actuals(rel: ET.Element) -> tuple[float | None, float | None]:
    actual_rows = _attr_float(rel, "ActualRows")
    actual_executions = _attr_float(rel, "ActualExecutions")
    if actual_rows is None or actual_executions is None:
        rows, executions = _run_time_totals(rel)
        if actual_rows is None:
            actual_rows = rows
        if actual_executions is None:
            actual_executions = executions
    return actual_rows, actual_executions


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


def _expressions(rel: ET.Element) -> tuple[str, ...]:
    seen: set[str] = set()
    values: list[str] = []
    for scalar in _own_descendants(rel, "ScalarOperator"):
        raw = _attr_str(scalar, "ScalarString")
        if not raw:
            continue
        text = truncate(raw.strip(), _MAX_EXPRESSION_CHARS)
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


def _parameters(query_plan: ET.Element, statement_id: int) -> list[ParameterInfo]:
    found: dict[tuple[object, ...], ParameterInfo] = {}
    for column in _descendants(query_plan, "ColumnReference"):
        data_type = _attr_str(column, "ParameterDataType")
        if not data_type:
            continue
        name = _attr_str(column, "Column", "") or ""
        compiled = _attr_str(column, "ParameterCompiledValue") or _attr_str(column, "ParameterRuntimeValue")
        key = (name, data_type, compiled)
        found[key] = ParameterInfo(
            statement_id=statement_id,
            name=name,
            data_type=data_type,
            compiled_value=compiled,
        )
    return sorted(found.values(), key=lambda item: (item.name, item.data_type or "", item.compiled_value or ""))


def _warnings(query_plan: ET.Element, statement_id: int) -> list[WarningInfo]:
    found: dict[tuple[object, ...], WarningInfo] = {}
    containers: list[tuple[ET.Element, int | None]] = []
    for rel in _descendants(query_plan, "RelOp"):
        node_id = _attr_int(rel, "NodeId")
        for container in _children(rel, "Warnings"):
            containers.append((container, node_id))
    for container in _children(query_plan, "Warnings"):
        containers.append((container, None))
    for container, node_id in containers:
        for node in container.iter():
            if node is container:
                continue
            kind = local_name(node.tag)
            attributes = {key: value for key, value in sorted(node.attrib.items())}
            key = (node_id, kind, tuple(attributes.items()))
            found[key] = WarningInfo(
                statement_id=statement_id,
                node_id=node_id,
                kind=kind,
                attributes=attributes,
            )
    return list(found.values())


def parse_plan(
    source: str | bytes,
    *,
    limits: ParseLimits | None = None,
    source_name: str | None = None,
) -> ParsedPlan:
    """Parse a ShowPlan XML document into bounded, deterministic facts."""
    active = limits or ParseLimits()
    root, detected_name = load_plan_xml(source, limits=active.xml, source_name=source_name)

    statement_elements = [element for element in root.iter() if local_name(element.tag) == "StmtSimple"]
    if not statement_elements:
        raise PlanError("no_statements", "plan contains no StmtSimple statements")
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
        statement_text = truncate(_attr_str(statement_element, "StatementText", "") or "", active.max_text_chars)
        query_plan = _first_child(statement_element, "QueryPlan")

        if query_plan is not None:
            dop = _attr_int(query_plan, "DegreeOfParallelism")
            if dop is not None:
                max_dop = dop if max_dop is None else max(max_dop, dop)
            parameters.extend(_parameters(query_plan, statement_id))
            missing_indexes.extend(_missing_indexes(query_plan))
            warnings.extend(_warnings(query_plan, statement_id))

            for rel in _descendants(query_plan, "RelOp"):
                if len(operators) >= active.max_operators:
                    truncated = True
                    break
                subtree_cost = _attr_float(rel, "EstimatedTotalSubtreeCost")
                cost_percent = None
                if subtree_cost is not None and statement_cost > 0:
                    cost_percent = (subtree_cost / statement_cost) * 100.0
                actual_rows, actual_executions = _actuals(rel)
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
                        cost_percent=cost_percent,
                        object_name=object_name,
                        index_name=index_name,
                        child_count=len(_children(rel, "RelOp")),
                        expressions=_expressions(rel),
                    )
                )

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
                operator_count=sum(1 for operator in operators if operator.statement_id == statement_id),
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
        deduped_parameters[(item.statement_id, item.name, item.data_type, item.compiled_value)] = item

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
    )
