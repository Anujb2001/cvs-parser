"""Query results in the shape the Data Grid expects: the first page of rows,
and a query_id to page through the rest (same as an AI query result)."""

from typing import List, Tuple

from app.core import result_cache
from app.core.config import settings


def grid_result(client, columns: List[Tuple[str, str]], source: str, order_by: str, params: dict) -> dict:
    """SELECT the (name, expression) columns FROM the source subquery."""
    cap = settings.AGENT_MAX_RESULT_ROWS
    # Aliases that differ from the source's columns: an alias named like a
    # column would be used in the other expressions instead of the column
    selected = ", ".join(f"{expr} AS out_{name}" for name, expr in columns)
    rows = [
        list(r)
        for r in client.query(
            f"SELECT {selected} FROM ({source}) ORDER BY {order_by} LIMIT {cap + 1}", parameters=params
        ).result_rows
    ]
    truncated = len(rows) > cap
    rows = rows[:cap]
    names = [name for name, _ in columns]
    page = settings.AGENT_PAGE_SIZE
    return {
        "status": "SUCCESS",
        "kind": "SQL",
        "generated_sql": "",
        "columns": names,
        "rows": rows[:page],
        "query_id": result_cache.store(names, rows) if len(rows) > page else None,
        "total_rows": len(rows),
        "truncated": truncated,
    }
