"""IPDR analysis: which calling / messaging apps the numbers of a case used.

POST /analyse classifies every IPDR record of a case with the signatures in
app/core/voip_signatures.py and stores the records that match in
forensic_logs.ipdr_app_events (replacing the case's previous result). The
other endpoints read that table.

All work runs inside ClickHouse (one INSERT ... SELECT), so it scales with the
database, not with backend memory.
"""

import threading
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.core import ip_owner, result_cache
from app.core.config import settings
from app.core.database import get_clickhouse_client
from app.core.voip_signatures import as_dicts, classification_sql, distinct_columns, lookup_sql

router = APIRouter()

RAW = "forensic_logs.ipdr_records"
EVENTS = "forensic_logs.ipdr_app_events"

# public_ip / dest_ip hold 0.0.0.0 when the record has no IPv4 address
# (IPv6-only session): use the IPv6 column then.
DEST_ADDRESS = (
    "if(dest_ip != toIPv4('0.0.0.0'), IPv4NumToString(dest_ip), "
    "ifNull(toString(dest_ip_v6), ''))"
)
PUBLIC_ADDRESS = (
    "if(public_ip != toIPv4('0.0.0.0'), IPv4NumToString(public_ip), "
    "ifNull(toString(public_ip_v6), ''))"
)

EVENT_COLUMNS = [
    "case_id", "source_type", "operator", "msisdn", "imei", "imsi",
    "app", "category", "confidence", "rule_id",
    "dest_ip", "dest_port", "public_ip", "public_port",
    "session_start", "session_end", "event_time", "upload_bytes", "download_bytes",
    "cell_id", "latitude", "longitude", "file_id", "record_hash", "ingested_at",
]

# One analysis per case at a time: two at once would both delete the old
# result and then both insert, storing every record twice.
_case_locks: dict = {}
_locks_guard = threading.Lock()


def _case_lock(case_id: str) -> threading.Lock:
    with _locks_guard:
        return _case_locks.setdefault(case_id, threading.Lock())


def _analyse_sql() -> str:
    select = {
        "app": lookup_sql("rule_id", "app"),
        "category": lookup_sql("rule_id", "category"),
        "confidence": lookup_sql("rule_id", "confidence"),
        "dest_ip": "dst",
        "public_ip": PUBLIC_ADDRESS,
    }
    columns = ", ".join(EVENT_COLUMNS)
    values = ", ".join(
        f"{select[c]} AS {c}" if c in select else c for c in EVENT_COLUMNS
    )
    # Rules that need several addresses within 10 minutes count them first
    distinct = "".join(
        f", {expr} AS {alias}" for alias, expr in distinct_columns("dst", "dest_port", "event_time")
    )
    return f"""
        INSERT INTO {EVENTS} ({columns})
        SELECT {values}
        FROM (
            SELECT *, record_hash, {classification_sql("dst", "dest_port")} AS rule_id
            FROM (
                SELECT *, record_hash{distinct}
                FROM (
                    SELECT *, record_hash, {DEST_ADDRESS} AS dst
                    FROM {RAW}
                    WHERE case_id = {{case_id:String}}
                )
            )
        )
        WHERE rule_id != ''
    """


class AnalyseRequest(BaseModel):
    case_id: str


@router.post("/analyse")
def analyse_case(req: AnalyseRequest):
    """Classify the case's IPDR records and store the app records found.

    Re-running replaces the previous result, so it is the way to include
    newly uploaded files or changed signatures."""
    case_id = req.case_id.strip()
    if not case_id:
        raise HTTPException(status_code=400, detail="case_id is required.")

    client = get_clickhouse_client()
    raw_count = client.query(
        f"SELECT count() FROM {RAW} WHERE case_id = {{case_id:String}}",
        parameters={"case_id": case_id},
    ).result_rows[0][0]
    if raw_count == 0:
        raise HTTPException(
            status_code=404,
            detail=f"No IPDR records in case {case_id}. Upload IPDR files first.",
        )

    lock = _case_lock(case_id)
    if not lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="An analysis of this case is already running. Wait for it to finish.",
        )
    try:
        client.command(
            f"DELETE FROM {EVENTS} WHERE case_id = {{case_id:String}}",
            parameters={"case_id": case_id},
        )
        client.command(_analyse_sql(), parameters={"case_id": case_id})
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"IPDR analysis failed: {type(e).__name__}: {e}"
        )
    finally:
        lock.release()

    return _summary(client, case_id, just_analysed=True)


@router.get("/summary")
def get_summary(case_id: str):
    """The case's last analysis result, without running it again."""
    return _summary(get_clickhouse_client(), case_id.strip())


def _summary(client, case_id: str, just_analysed: bool = False) -> dict:
    # No byte totals: Airtel repeats the whole data session's volume on every
    # flow row of the session, so sums would count it many times over.
    p = {"case_id": case_id}
    q = lambda sql: client.query(sql, parameters=p).result_rows  # noqa: E731

    raw_count, raw_last_ingested = q(
        f"SELECT count(), toString(max(ingested_at)) FROM {RAW} WHERE case_id = {{case_id:String}}"
    )[0]
    totals = q(f"""
        SELECT count(), countIf(category = 'CALL'), countIf(category = 'MESSAGING'),
               uniqExactIf(msisdn, category = 'CALL'), uniqExact(msisdn),
               toString(max(analysed_at))
        FROM {EVENTS} WHERE case_id = {{case_id:String}}
    """)[0]
    (app_records, call_records, messaging_records,
     numbers_with_calls, numbers_with_apps, analysed_at) = totals
    # Without app records there is no trace of an earlier run: an analysis
    # that found nothing reads as 'not analysed' later on.
    analysed = just_analysed or app_records > 0

    # Records uploaded after the analysis ran are not in it yet
    stale = bool(analysed and raw_last_ingested and raw_last_ingested > analysed_at)

    confidence: dict = {}
    for app, category, level, n in q(f"""
        SELECT app, category, confidence, count()
        FROM {EVENTS} WHERE case_id = {{case_id:String}}
        GROUP BY ALL
    """):
        confidence.setdefault((app, category), {})[level] = n

    apps = [
        {
            "app": r[0], "category": r[1], "records": r[2], "numbers": r[3],
            "first_seen": r[4], "last_seen": r[5],
            "source_types": r[6],
            # records per confidence level, e.g. {"HIGH": 120, "LOW": 4}
            "confidence": confidence.get((r[0], r[1]), {}),
        }
        for r in q(f"""
            SELECT app, category, count() AS records, uniqExact(msisdn),
                   toString(min(event_time)), toString(max(event_time)),
                   groupUniqArray(source_type)
            FROM {EVENTS} WHERE case_id = {{case_id:String}}
            GROUP BY app, category
            ORDER BY category, records DESC
        """)
    ]

    numbers = [
        {
            "msisdn": r[0], "app": r[1], "category": r[2], "records": r[3],
            "destinations": r[4], "first_seen": r[5], "last_seen": r[6],
            "imeis": r[7], "source_type": r[8],
        }
        for r in q(f"""
            SELECT msisdn, app, category, count() AS records, uniqExact(dest_ip),
                   toString(min(event_time)), toString(max(event_time)),
                   arrayFilter(x -> x != '', groupUniqArray(5)(imei)),
                   any(source_type)
            FROM {EVENTS} WHERE case_id = {{case_id:String}}
            GROUP BY msisdn, app, category
            ORDER BY category, records DESC
            LIMIT 1000
        """)
    ]

    return {
        "status": "SUCCESS",
        "case_id": case_id,
        "analysed": analysed,
        "analysed_at": analysed_at if app_records else None,
        "stale": stale,
        "totals": {
            "ipdr_records": raw_count,
            "app_records": app_records,
            "call_records": call_records,
            "messaging_records": messaging_records,
            "numbers_with_calls": numbers_with_calls,
            "numbers_with_apps": numbers_with_apps,
        },
        "apps": apps,
        "numbers": numbers,
        "numbers_truncated": len(numbers) == 1000,
    }


GRID_COLUMNS = [
    # The connection's time; session_start/end are the data session's
    # (Airtel) or IP allocation's (Jio) and can be up to 2 hours away.
    ("time", "toString(event_time)"),
    ("session_start", "toString(session_start)"),
    ("session_end", "toString(session_end)"),
    ("msisdn", "msisdn"),
    ("app", "app"),
    ("category", "category"),
    ("confidence", "confidence"),
    ("dest_ip", "dest_ip"),
    ("dest_port", "dest_port"),
    # Who owns the destination: operator, ISP, cloud, CDN or app company
    ("dest_owner", ip_owner.owner_sql("dest_ip", "owner")),
    ("dest_owner_type", ip_owner.owner_sql("dest_ip", "kind")),
    ("dest_asn", ip_owner.owner_sql("dest_ip", "asn")),
    ("dest_country", ip_owner.owner_sql("dest_ip", "country")),
    ("public_ip", "public_ip"),
    ("public_port", "public_port"),
    ("upload_bytes", "upload_bytes"),
    ("download_bytes", "download_bytes"),
    ("imei", "imei"),
    ("cell_id", "cell_id"),
    ("operator", "operator"),
    ("source_type", "source_type"),
    ("rule_id", "rule_id"),
    ("file_id", "file_id"),
]


@router.get("/events")
def get_events(
    case_id: str,
    app: Optional[str] = None,
    category: Optional[str] = Query(None, pattern="^(CALL|MESSAGING)$"),
    msisdn: Optional[str] = None,
):
    """App records of the case for the Data Grid, in time order. Same shape as
    an AI query result: the first page, and a query_id to page through the rest."""
    filters = ["case_id = {case_id:String}"]
    params = {"case_id": case_id.strip()}
    for name, value in (("app", app), ("category", category), ("msisdn", msisdn)):
        if value:
            filters.append(f"{name} = {{{name}:String}}")
            params[name] = value.strip()

    cap = settings.AGENT_MAX_RESULT_ROWS
    sql = (
        "SELECT " + ", ".join(f"{expr} AS {name}" for name, expr in GRID_COLUMNS)
        + f" FROM {EVENTS} WHERE " + " AND ".join(filters)
        + f" ORDER BY event_time, msisdn LIMIT {cap + 1}"
    )
    rows = [list(r) for r in get_clickhouse_client().query(sql, parameters=params).result_rows]
    truncated = len(rows) > cap
    rows = rows[:cap]

    columns = [name for name, _ in GRID_COLUMNS]
    page = settings.AGENT_PAGE_SIZE
    return {
        "status": "SUCCESS",
        "kind": "SQL",
        "generated_sql": "",
        "columns": columns,
        "rows": rows[:page],
        "query_id": result_cache.store(columns, rows) if len(rows) > page else None,
        "total_rows": len(rows),
        "truncated": truncated,
    }


@router.get("/destinations")
def get_destinations(
    case_id: str,
    owner_type: Optional[str] = None,
    limit: int = Query(300, ge=1, le=2000),
):
    """Who the case's IPDR records talk to, per owning network (all records,
    not only app records): operator / ISP / cloud / CDN / app company, with
    how many records and numbers, the busiest addresses and ports."""
    owner_expr = ip_owner.owner_sql("dst", "owner")
    kind_expr = ip_owner.owner_sql("dst", "kind")
    params = {"case_id": case_id.strip()}
    having = ""
    if owner_type is not None:
        having = "HAVING owner_kind = {owner_type:String}"
        params["owner_type"] = owner_type
    rows = get_clickhouse_client().query(f"""
        SELECT owner AS owner_name, kind AS owner_kind, arraySort(groupUniqArray(asn)), any(country),
               count() AS records, uniqExact(msisdn), uniqExact(dst),
               topK(5)(dst), topK(5)(dest_port)
        FROM (
            SELECT msisdn, dest_port, dst,
                   {ip_owner.owner_sql("dst", "asn")} AS asn,
                   {owner_expr} AS owner, {kind_expr} AS kind,
                   {ip_owner.owner_sql("dst", "country")} AS country
            FROM (
                SELECT msisdn, dest_port, {DEST_ADDRESS} AS dst
                FROM {RAW} WHERE case_id = {{case_id:String}}
            )
            WHERE dst != ''
        )
        -- by owner, not ASN: Amazon, Vi and others announce several ASNs
        GROUP BY owner, kind
        {having}
        ORDER BY records DESC
        LIMIT {int(limit)}
    """, parameters=params).result_rows
    return {
        "status": "SUCCESS",
        "case_id": case_id,
        "database": ip_owner.status(),
        "owners": [
            {
                "owner": r[0] or "Unknown (not in the IP owner database)",
                "owner_type": r[1], "asns": [a for a in r[2] if a], "country": r[3],
                "records": r[4], "numbers": r[5], "addresses": r[6],
                "top_addresses": r[7], "top_ports": r[8],
            }
            for r in rows
        ],
    }


@router.get("/ip-owner")
def get_ip_owner(ip: str):
    """Owner of one IP address (offline IP owner database)."""
    result = ip_owner.lookup(ip)
    if result is None:
        raise HTTPException(status_code=400, detail=f"'{ip}' is not an IPv4 or IPv6 address.")
    return result


@router.get("/ip-owner/status")
def get_ip_owner_status():
    return ip_owner.status()


@router.get("/signatures")
def get_signatures():
    """The rules used to recognise apps, in the order they are tried."""
    return {"signatures": as_dicts()}
