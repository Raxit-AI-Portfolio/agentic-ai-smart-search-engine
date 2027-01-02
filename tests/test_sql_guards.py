"""Unit tests for the check of model-written SQL. No model or database is called."""

import pytest

from agentic_core.services.sql_service import _check_generated_sql


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM ss.get_orders($1::date)",
        "  select count(*) from ss.get_orders() where total > $1::numeric;",
    ],
)
def test_query_on_the_planned_object_passes(query: str) -> None:
    """A SELECT on the planned object is accepted."""
    _check_generated_sql(query, "get_orders")


@pytest.mark.parametrize(
    "query",
    [
        "DELETE FROM ss.get_orders",
        "SELECT * FROM ss.get_invoices()",
        "SELECT * FROM ss.get_orders() JOIN ss.get_invoices() USING (id)",
        "SELECT pg_sleep(60) FROM ss.get_orders()",
        "SELECT * FROM ss.get_orders(), dbo.orders",
        "SELECT 1",
    ],
)
def test_other_query_is_rejected(query: str) -> None:
    """Anything beyond a SELECT on the planned object raises."""
    with pytest.raises(ValueError):
        _check_generated_sql(query, "get_orders")
