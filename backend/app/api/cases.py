"""The cases on this system, and the suspect numbers in a case's records."""

import asyncio
import re
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.core import database
from app.core.database import get_clickhouse_client
from app.core.numbers import is_service_sql
from app.core.records import RECORD_TYPES, records_sql

router = APIRouter()

CASE_ID_MAX = 50  # cases.case_id
TITLE_MAX = 255


class NewCase(BaseModel):
    case_id: str
    title: Optional[str] = None


def _pool():
    if database.postgres_pool is None:
        raise HTTPException(status_code=503, detail="PostgreSQL is not available.")
    return database.postgres_pool


def _record_counts() -> dict:
    """{case_id: {"CDR": n, ...}} of every case that has records."""
    union = " UNION ALL ".join(
        f"SELECT case_id, '{t}' AS record_type, count() AS n "
        f"FROM forensic_logs.{t.lower()}_records GROUP BY case_id"
        for t in RECORD_TYPES
    )
    counts: dict = {}
    for case_id, record_type, n in get_clickhouse_client().query(union).result_rows:
        counts.setdefault(case_id, {})[record_type] = n
    return counts


async def _all_cases() -> list:
    """Cases added on the screen, and those that only exist through their files
    (before cases could be added, an ID was simply typed at the upload)."""
    async with _pool().acquire() as conn:
        added = await conn.fetch("SELECT case_id, title, created_at FROM cases")
        imported = await conn.fetch("SELECT case_id, max(created_at) AS last FROM import_jobs GROUP BY case_id")
    counts = await asyncio.to_thread(_record_counts)
    titles = {r["case_id"]: r["title"] for r in added}
    used = {r["case_id"]: r["created_at"] for r in added}
    for r in imported:
        used[r["case_id"]] = max(filter(None, (used.get(r["case_id"]), r["last"])))
    cases = [
        {
            "case_id": case_id,
            # The title column cannot be empty: it holds the ID when none was given
            "title": titles.get(case_id) if titles.get(case_id) != case_id else None,
            "records": counts.get(case_id, {}),
            "last_used": used[case_id].isoformat() if used.get(case_id) else None,
        }
        for case_id in {*titles, *used, *counts}
        if case_id.strip()
    ]
    cases.sort(key=lambda c: c["case_id"])
    cases.sort(key=lambda c: c["last_used"] or "", reverse=True)
    return cases


@router.get("")
async def list_cases():
    """All cases, the last used first."""
    return {"cases": await _all_cases()}


@router.post("", status_code=201)
async def add_case(body: NewCase):
    """Add an empty case. Files are then uploaded into it."""
    case_id = re.sub(r"\s+", " ", body.case_id).strip()
    title = re.sub(r"\s+", " ", body.title or "").strip()
    if not case_id:
        raise HTTPException(400, "Enter a case number.")
    if len(case_id) > CASE_ID_MAX:
        raise HTTPException(400, f"A case number has at most {CASE_ID_MAX} characters.")
    if len(title) > TITLE_MAX:
        raise HTTPException(400, f"A title has at most {TITLE_MAX} characters.")
    if not case_id.isprintable():
        raise HTTPException(400, "The case number contains characters that cannot be shown.")
    # "cr-1" next to "CR-1" would split one case's files over two cases
    same = next((c["case_id"] for c in await _all_cases() if c["case_id"].lower() == case_id.lower()), None)
    if same:
        raise HTTPException(409, f"Case {same} already exists. Choose it from the list.")
    async with _pool().acquire() as conn:
        await conn.execute(
            "INSERT INTO cases (case_id, title) VALUES ($1, $2) ON CONFLICT (case_id) DO NOTHING",
            case_id, title or case_id,
        )
    return {"case_id": case_id, "title": title or None, "records": {}, "last_used": None}


@router.get("/suspects")
def case_suspects(case_id: str):
    """Numbers whose own CDR, IPDR or GPRS was requested ("Suspect Mobile"
    files). Numbers that only appear in tower or app dumps are not suspects."""
    rows = get_clickhouse_client().query(
        f"""
        SELECT number, record_type, count() AS n, toString(min(ts)), toString(max(ts))
        FROM ({records_sql(raw_filter="source_type = 'MOBILE'")})
        WHERE number != '' AND NOT {is_service_sql('raw_number')}
        GROUP BY number, record_type ORDER BY number, record_type
        """,
        parameters={"case_id": case_id.strip()},
    ).result_rows
    suspects: dict = {}
    for number, record_type, n, first, last in rows:
        s = suspects.setdefault(number, {"number": number, "records": {}, "first_seen": first, "last_seen": last})
        s["records"][record_type] = n
        s["first_seen"], s["last_seen"] = min(s["first_seen"], first), max(s["last_seen"], last)
    return {"suspects": list(suspects.values())}
