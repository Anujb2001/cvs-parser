"""Recent AI query results, kept in memory so the Data Grid can page through them.

The query runs once. Its rows are stored here under a random id, and the grid
fetches further pages by id while the officer scrolls. Pages come from the
stored rows, not from re-running the SQL with OFFSET: without an ORDER BY,
ClickHouse may return rows in a different order each run, so pages would skip
or repeat rows.

Only the last few results are kept (oldest dropped first), and each expires
after a while; the grid then asks the officer to run the query again.
"""

import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import List, Optional

from app.core.config import settings


@dataclass
class CachedResult:
    columns: List[str]
    rows: list
    created: float = field(default_factory=time.monotonic)


_results: "OrderedDict[str, CachedResult]" = OrderedDict()


def _expire() -> None:
    now = time.monotonic()
    for key in [k for k, r in _results.items() if now - r.created > settings.AGENT_RESULT_TTL_SECONDS]:
        del _results[key]
    while len(_results) > settings.AGENT_RESULT_CACHE_SIZE:
        _results.popitem(last=False)


def store(columns: List[str], rows: list) -> str:
    query_id = secrets.token_urlsafe(12)
    _results[query_id] = CachedResult(columns, rows)
    _expire()
    return query_id


def get(query_id: str) -> Optional[CachedResult]:
    _expire()
    return _results.get(query_id)
