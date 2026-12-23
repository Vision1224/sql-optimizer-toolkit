"""Shared fixtures and synthetic ShowPlan builders."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLANS = ROOT / "sql_optimizer_toolkit" / "demo" / "plans"
NAMESPACE = "http://schemas.microsoft.com/sqlserver/2004/07/showplan"


def _wrap(statements: str, *, namespace: bool = True) -> bytes:
    ns = f' xmlns="{NAMESPACE}"' if namespace else ""
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f"<ShowPlanXML{ns}><BatchSequence><Batch><Statements>{statements}"
        "</Statements></Batch></BatchSequence></ShowPlanXML>"
    ).encode()


def _statement(
    *,
    statement_id: int = 1,
    text: str = "SELECT 1",
    cost: str = "1.0",
    rows: str = "1",
    attrs: str = "",
    query_plan: str = "",
) -> str:
    return (
        f'<StmtSimple StatementId="{statement_id}" StatementText="{text}" '
        f'StatementSubTreeCost="{cost}" StatementEstRows="{rows}" {attrs}>'
        f"{query_plan}</StmtSimple>"
    )


def _query_plan(*, relops: str = "", attrs: str = "", extra: str = "") -> str:
    return f"<QueryPlan {attrs}>{extra}{relops}</QueryPlan>"


def _relop(
    *,
    node_id: int = 0,
    physical: str = "Table Scan",
    logical: str = "Table Scan",
    cost: str = "1.0",
    rows: str = "100",
    attrs: str = "",
    body: str = "",
    children: str = "",
) -> str:
    return (
        f'<RelOp NodeId="{node_id}" PhysicalOp="{physical}" LogicalOp="{logical}" '
        f'EstimateRows="{rows}" EstimatedTotalSubtreeCost="{cost}" {attrs}>'
        f"{body}{children}</RelOp>"
    )


@pytest.fixture(scope="session")
def plans_dir() -> Path:
    return PLANS


@pytest.fixture(scope="session")
def baseline_path() -> Path:
    return PLANS / "orders_baseline.sqlplan"


@pytest.fixture(scope="session")
def candidate_path() -> Path:
    return PLANS / "orders_optimized.sqlplan"


@pytest.fixture(scope="session")
def actual_path() -> Path:
    return PLANS / "checkout_actual.sqlplan"


@pytest.fixture()
def plan_factory() -> SimpleNamespace:
    return SimpleNamespace(
        wrap=_wrap,
        statement=_statement,
        query_plan=_query_plan,
        relop=_relop,
    )
