"""Where a mobile number was: movement trail, towers, night stay, companions.

Hand-written, parameterised ClickHouse queries (no LLM), used by the Map tab
and by the AI query bar when an officer asks for a number's location.

Which number a record's cell belongs to
---------------------------------------
A CDR row's cell ID is the location of the number the row is *about*, not of
the other party:
    Airtel / VI   caller_id is always that number ("Target No" / "A Party").
    Jio           caller_id is the calling party, so on incoming calls and
                  SMS (VOICE_IN / SMS_IN) the number is receiver_id.
IPDR and GPRS rows have one number, msisdn.

Numbers are compared in their clean form (app/core/numbers.py), because the same
number appears as 9876543210, 919876543210 or 09876543210 depending on the file.
"""

import asyncio
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.parse_tower_file import normalize_cgi
from app.core import database
from app.core.database import get_clickhouse_client
from app.core.numbers import number_sql, normalize_number
from app.core.records import CDR_OTHER, CDR_SUBJECT, TIME_FILTER, located, parse_time, records_sql
from app.core.tower_locations import TOWER_DICT

router = APIRouter()

# Hours counted as night (home / night stay) and as working hours (day location)
NIGHT_HOURS = "toHour(ts) >= 23 OR toHour(ts) < 6"
DAY_HOURS = "toHour(ts) >= 9 AND toHour(ts) < 18"
MAX_EVENTS = 5000


def _records_sql(number_filter: str) -> str:
    """Every CDR / IPDR / GPRS record of the case, one row per record, with the
    number it locates as `number`. `number_filter` is a condition on `number`."""
    cdr_cell = "lower(if(cell_id != '', cell_id, first_cgi))"
    return f"""
        SELECT * FROM (
            SELECT 'CDR' AS record_type, source_type, operator,
                   {number_sql(CDR_SUBJECT)} AS number,
                   call_timestamp AS ts,
                   duration,
                   toString(call_type) AS activity,
                   {CDR_OTHER} AS other_party,
                   {cdr_cell} AS cell,
                   {located(cdr_cell, 'latitude')} AS lat,
                   {located(cdr_cell, 'longitude')} AS lon,
                   imei, file_id
            FROM forensic_logs.cdr_records
            WHERE case_id = {{case_id:String}}
            UNION ALL
            SELECT 'IPDR', source_type, operator, {number_sql('msisdn')},
                   session_start, toUInt32(greatest(dateDiff('second', session_start, session_end), 0)),
                   'DATA',
                   if(dest_ip != toIPv4('0.0.0.0'), toString(dest_ip), ifNull(toString(dest_ip_v6), '')),
                   lower(cell_id),
                   {located('lower(cell_id)', 'latitude')},
                   {located('lower(cell_id)', 'longitude')},
                   imei, file_id
            FROM forensic_logs.ipdr_records
            WHERE case_id = {{case_id:String}}
            UNION ALL
            SELECT 'GPRS', source_type, operator, {number_sql('msisdn')},
                   session_start, toUInt32(greatest(dateDiff('second', session_start, session_end), 0)),
                   'DATA',
                   ifNull(toString(destination_ip), ''),
                   lower(cgi),
                   {located('lower(cgi)', 'latitude')},
                   {located('lower(cgi)', 'longitude')},
                   imei, file_id
            FROM forensic_logs.gprs_records
            WHERE case_id = {{case_id:String}}
        )
        WHERE {number_filter}
          AND ({{time_from:Nullable(DateTime)}} IS NULL OR ts >= {{time_from:Nullable(DateTime)}})
          AND ({{time_to:Nullable(DateTime)}} IS NULL OR ts <= {{time_to:Nullable(DateTime)}})
    """


def _params(case_id: str, number: str, time_from: Optional[str], time_to: Optional[str]) -> dict:
    num = normalize_number(number)
    if not num:
        raise HTTPException(status_code=400, detail="Enter a mobile number with at least 10 digits.")
    return {
        "case_id": case_id,
        "number": num,
        "time_from": parse_time(time_from, "from"),
        "time_to": parse_time(time_to, "to"),
    }


async def _tower_details(cells: List[str]) -> Dict[str, dict]:
    """Address, site and azimuth from the Postgres tower master, by lower-case cell ID."""
    if not cells or database.postgres_pool is None:
        return {}
    async with database.postgres_pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT cell_id, operator, circle, town, site_name, site_address, landmark, azimuth, status
            FROM cell_towers WHERE cell_id = ANY($1::text[])
            """,
            [normalize_cgi(c) for c in cells],
        )
    return {r["cell_id"]: dict(r) for r in rows}


def _query_profile(params: dict) -> Tuple[list, list]:
    client = get_clickhouse_client()
    base = _records_sql("number = {number:String}")
    towers = client.query(
        f"""
        SELECT cell,
               any(lat) AS lat, any(lon) AS lon,
               count() AS events,
               countIf({NIGHT_HOURS}) AS night_events,
               uniqExactIf(toDate(ts), {NIGHT_HOURS}) AS nights,
               countIf({DAY_HOURS}) AS day_events,
               uniqExactIf(toDate(ts), {DAY_HOURS}) AS days,
               toString(min(ts)) AS first_seen,
               toString(max(ts)) AS last_seen,
               groupUniqArray(operator) AS operators
        FROM ({base})
        GROUP BY cell
        ORDER BY events DESC
        """,
        parameters=params,
    ).named_results()
    events = client.query(
        f"""
        SELECT toString(ts) AS ts, record_type, source_type, operator, activity,
               other_party, duration, cell, lat, lon, imei, file_id
        FROM ({base})
        ORDER BY ts, record_type
        LIMIT {MAX_EVENTS + 1}
        """,
        parameters=params,
    ).named_results()
    return list(towers), list(events)


def _best(towers: List[dict], count_key: str, days_key: str) -> Optional[dict]:
    """Located tower with the most distinct days/nights, then the most events."""
    candidates = [t for t in towers if t["lat"] is not None and t[count_key] > 0]
    if not candidates:
        return None
    return max(candidates, key=lambda t: (t[days_key], t[count_key]))


async def build_location_profile(
    case_id: str, number: str, time_from: Optional[str] = None, time_to: Optional[str] = None
) -> dict:
    """Everything the Map tab shows for one number."""
    params = _params(case_id, number, time_from, time_to)
    try:
        towers, events = await asyncio.to_thread(_query_profile, params)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Location query failed: {e}")

    # Records without a cell ID count as events but are not a tower
    no_cell_events = sum(t["events"] for t in towers if not t["cell"])
    towers = [t for t in towers if t["cell"]]
    details = await _tower_details([t["cell"] for t in towers])
    for t in towers:
        d = details.get(t["cell"], {})
        t["address"] = d.get("site_address") or d.get("landmark")
        t["town"] = d.get("town")
        t["site_name"] = d.get("site_name")
        t["azimuth"] = d.get("azimuth")
        t["in_master"] = bool(d)

    truncated = len(events) > MAX_EVENTS
    events = events[:MAX_EVENTS]
    located_events = [e for e in events if e["lat"] is not None]
    unlocated = [t for t in towers if t["lat"] is None]

    def place(t: Optional[dict]) -> Optional[dict]:
        return None if t is None else {k: t[k] for k in ("cell", "lat", "lon", "address", "town")}

    by_cell = {t["cell"]: t for t in towers}
    last_located = located_events[-1] if located_events else None
    return {
        "status": "SUCCESS",
        "case_id": case_id,
        "number": params["number"],
        "time_from": params["time_from"],
        "time_to": params["time_to"],
        "summary": {
            "events": sum(t["events"] for t in towers) + no_cell_events,
            "events_located": sum(t["events"] for t in towers if t["lat"] is not None),
            "towers": len(towers),
            "towers_unlocated": len(unlocated),
            "first_seen": events[0]["ts"] if events else None,
            "last_seen": events[-1]["ts"] if events else None,
            "last_location": None
            if last_located is None
            else {"ts": last_located["ts"], **place(by_cell[last_located["cell"]])},
            "night_stay": place(_best(towers, "night_events", "nights")),
            "day_location": place(_best(towers, "day_events", "days")),
            "operators": sorted({op for t in towers for op in t["operators"]}),
        },
        "towers": towers,
        "unlocated_cells": [t["cell"] for t in unlocated][:50],
        "events": events,
        "events_truncated": truncated,
    }


@router.get("/profile")
async def location_profile(
    case_id: str,
    number: str,
    time_from: Optional[str] = Query(None, alias="from"),
    time_to: Optional[str] = Query(None, alias="to"),
):
    """Movement trail, towers, last location, night stay and day location of a number."""
    return await build_location_profile(case_id, number, time_from, time_to)


@router.get("/companions")
async def location_companions(
    case_id: str,
    number: str,
    window_minutes: int = Query(15, ge=1, le=240),
    time_from: Optional[str] = Query(None, alias="from"),
    time_to: Optional[str] = Query(None, alias="to"),
):
    """Numbers seen on the same tower as the target within ±window_minutes.

    Ranked by how many different towers they shared, then how many of the
    target's records had them nearby. Useful for co-movement / shadow phones.
    """
    params = _params(case_id, number, time_from, time_to)
    params["window"] = window_minutes * 60
    target = _records_sql("number = {number:String}")
    others = _records_sql("number != {number:String} AND length(number) >= 10 AND NOT match(number, '[A-Za-z]')")
    query = f"""
        SELECT o.number AS number,
               uniqExact(o.cell) AS shared_towers,
               uniqExact(t.cell, t.ts) AS meetings,
               toString(min(o.ts)) AS first_seen,
               toString(max(o.ts)) AS last_seen,
               groupUniqArray(10)(o.cell) AS cells,
               groupUniqArray(o.operator) AS operators
        FROM (SELECT cell, ts FROM ({target}) WHERE cell != '') AS t
        INNER JOIN (SELECT number, cell, ts, operator FROM ({others}) WHERE cell != '') AS o
            ON o.cell = t.cell
        WHERE abs(dateDiff('second', t.ts, o.ts)) <= {{window:UInt32}}
        GROUP BY o.number
        ORDER BY shared_towers DESC, meetings DESC, number
        LIMIT 200
    """
    try:
        rows = await asyncio.to_thread(
            lambda: list(get_clickhouse_client().query(query, parameters=params).named_results())
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Companion query failed: {e}")
    return {
        "status": "SUCCESS",
        "number": params["number"],
        "window_minutes": window_minutes,
        "companions": rows,
    }


class CommonPlacesRequest(BaseModel):
    case_id: str
    numbers: List[str] = Field(min_length=2, max_length=20)
    window_minutes: int = Field(15, ge=1, le=240)
    time_from: Optional[str] = None
    time_to: Optional[str] = None


@router.post("/common")
async def common_places(req: CommonPlacesRequest):
    """Where and when two or more numbers were on the same cell.

    meetings: two numbers on one cell within the window (a lead, not proof
    that they met). places: cells used by at least two of them at any time."""
    numbers = sorted({normalize_number(n) for n in req.numbers if n.strip()})
    if "" in numbers:
        raise HTTPException(400, "Every mobile number needs at least 10 digits.")
    if len(numbers) < 2:
        raise HTTPException(400, "Enter at least two different numbers.")
    params = {
        "case_id": req.case_id.strip(), "numbers": numbers, "window": req.window_minutes * 60,
        "time_from": parse_time(req.time_from, "from"), "time_to": parse_time(req.time_to, "to"),
    }
    base = f"""SELECT number, cell, ts, lat, lon FROM ({records_sql()})
               WHERE number IN {{numbers:Array(String)}} AND cell != '' AND {TIME_FILTER}"""
    meetings_sql = f"""
        SELECT a.number AS number_a, b.number AS number_b, a.cell AS cell, toDate(a.ts) AS day,
               any(a.lat) AS lat, any(a.lon) AS lon,
               uniqExact(a.ts) AS times, toString(min(least(a.ts, b.ts))) AS first_time,
               toString(max(greatest(a.ts, b.ts))) AS last_time,
               min(abs(dateDiff('second', a.ts, b.ts))) AS closest_seconds
        FROM ({base}) AS a INNER JOIN ({base}) AS b ON a.cell = b.cell
        WHERE a.number < b.number AND abs(dateDiff('second', a.ts, b.ts)) <= {{window:UInt32}}
        GROUP BY number_a, number_b, cell, day
        ORDER BY first_time LIMIT 2000"""
    places_sql = f"""
        SELECT cell, any(lat) AS lat, any(lon) AS lon, uniqExact(number) AS shared_by,
               arraySort(groupUniqArray(number)) AS numbers, count() AS records,
               toString(min(ts)) AS first_seen, toString(max(ts)) AS last_seen
        FROM ({base}) GROUP BY cell HAVING shared_by >= 2
        ORDER BY shared_by DESC, records DESC LIMIT 500"""

    def run():
        client = get_clickhouse_client()
        return (
            list(client.query(meetings_sql, parameters=params).named_results()),
            list(client.query(places_sql, parameters=params).named_results()),
        )

    try:
        meetings, places = await asyncio.to_thread(run)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Common-place search failed: {e}")
    details = await _tower_details(list({r["cell"] for r in meetings + places}))
    for row in meetings + places:
        tower = details.get(row["cell"], {})
        row["address"] = tower.get("site_address") or tower.get("landmark")
    for row in meetings:
        row["day"] = str(row["day"])
    return {"numbers": numbers, "window_minutes": req.window_minutes, "meetings": meetings, "places": places}


def plain_rows(profile: Dict[str, Any]) -> Tuple[List[str], List[list]]:
    """The profile's events as columns + rows, for the Data Grid tab."""
    columns = ["ts", "record_type", "source_type", "operator", "activity", "other_party",
               "duration", "cell", "lat", "lon", "imei", "file_id"]
    return columns, [[e[c] for c in columns] for e in profile["events"]]
