"""IPDR analysis: which calling / messaging apps the numbers of a case used.

POST /analyse classifies every IPDR record of a case with the signatures in
app/core/voip_signatures.py and stores the records that match in
forensic_logs.ipdr_app_events (replacing the case's previous result). The
other endpoints read that table.

All work runs inside ClickHouse (one INSERT ... SELECT), so it scales with the
database, not with backend memory.
"""

import ipaddress
import threading
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.core import ip_owner
from app.core.database import get_clickhouse_client
from app.core.grid import grid_result
from app.core.numbers import number_sql
from app.core.records import DEST_ADDRESS, PUBLIC_ADDRESS, parse_time
from app.core.voip_signatures import DIRECT_RULES, RELAY_RULES, as_dicts, classification_sql, distinct_columns, lookup_sql

router = APIRouter()

RAW = "forensic_logs.ipdr_records"
EVENTS = "forensic_logs.ipdr_app_events"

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

    return grid_result(
        get_clickhouse_client(),
        GRID_COLUMNS,
        f"SELECT * FROM {EVENTS} WHERE {' AND '.join(filters)}",
        "event_time, msisdn",
        params,
    )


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


# ---- IP address -> phone number --------------------------------------------

def _address_kind(ip) -> tuple:
    """(kind, explanation) of an address, as an officer needs to know it."""
    if ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10"):
        return "SHARED", "Operator-internal shared address (CGNAT): not visible on the internet"
    if ip.is_private or ip.is_loopback or ip.is_link_local:
        return "PRIVATE", "Private address: only valid inside one operator's or home network"
    if ip.version == 6:
        return "PUBLIC_V6", "Public IPv6 address: normally one phone"
    return "PUBLIC_V4", "Public IPv4 address: shared by many phones, told apart by the port"


@router.get("/resolve")
def resolve_ip(
    case_id: str,
    ip: str,
    time: str,
    port: Optional[int] = Query(None, ge=1, le=65535),
    tolerance_seconds: int = Query(60, ge=0, le=3600),
):
    """Which number of the case held an IP address (and port) at a time.

    certain is true only when the address identifies one phone: a public IPv6
    address, or a public IPv4 address with its port, held by one number."""
    try:
        address = ipaddress.ip_address(ip.strip())
    except ValueError:
        raise HTTPException(400, f"'{ip}' is not an IPv4 or IPv6 address.")
    at = parse_time(time, "time")
    if not at:
        raise HTTPException(400, "Enter the date and time of the connection.")
    kind, explanation = _address_kind(address)
    client = get_clickhouse_client()
    params = {"case_id": case_id.strip(), "ip": str(address), "port": port or 0, "at": at, "tol": tolerance_seconds}

    def search(ipdr: str, gprs: str) -> list:
        """Numbers with a session holding the address at the time."""
        port_ok = lambda col: f"({{port:UInt16}} = 0 OR {col} = {{port:UInt16}})"  # noqa: E731
        in_time = (
            "{at:DateTime} BETWEEN session_start - {tol:UInt32} AND "
            "greatest(session_end, session_start) + {tol:UInt32}"
        )
        check_port = address.version == 4 and kind == "PUBLIC_V4"
        return list(client.query(
            f"""
            SELECT {number_sql('msisdn')} AS number, count() AS records,
                   arrayFilter(x -> x != '', groupUniqArray(10)(imei)) AS imeis,
                   groupUniqArray(toString(operator)) AS operators,
                   arraySort(groupUniqArray(port)) AS ports,
                   toString(min(session_start)) AS session_from, toString(max(session_end)) AS session_to,
                   min(abs(dateDiff('second', seen, {{at:DateTime}}))) AS seconds_away,
                   groupUniqArray(5)(cell) AS cells, groupUniqArray(5)(file_id) AS files
            FROM (
                SELECT msisdn, imei, operator, public_port AS port, session_start, session_end,
                       event_time AS seen, cell_id AS cell, file_id
                FROM {RAW}
                WHERE case_id = {{case_id:String}} AND ({ipdr}) AND (
                    {in_time} OR abs(dateDiff('second', event_time, {{at:DateTime}})) <= {{tol:UInt32}})
                    AND {port_ok('public_port') if check_port else '1'}
                UNION ALL
                SELECT msisdn, imei, operator, translated_port, session_start, session_end,
                       session_start, cgi, file_id
                FROM forensic_logs.gprs_records
                WHERE case_id = {{case_id:String}} AND ({gprs}) AND {in_time}
                    AND {port_ok('translated_port') if check_port else '1'}
            )
            WHERE number != '' GROUP BY number ORDER BY seconds_away, records DESC LIMIT 200
            """,
            parameters=params,
        ).named_results())

    note = None
    if kind == "PUBLIC_V4":
        matches = search("public_ip = toIPv4({ip:String})", "translated_ip = toIPv4({ip:String})")
        if port is None:
            note = "Without the port these are only candidates: many phones share this address."
    elif address.version == 6:
        matches = search("public_ip_v6 = toIPv6({ip:String})", "ipv6 = toIPv6({ip:String})")
        if not matches and kind == "PUBLIC_V6":
            # A phone changes the second half of its IPv6 address, not the first
            params["low"] = str(ipaddress.ip_network(f"{address}/64", strict=False)[0])
            params["high"] = str(ipaddress.ip_network(f"{address}/64", strict=False)[-1])
            between = "BETWEEN toIPv6({low:String}) AND toIPv6({high:String})"
            matches = search(f"public_ip_v6 {between}", f"ipv6 {between}")
            kind = "PUBLIC_V6_PREFIX"
            if matches:
                note = "The exact address is not in the case; these numbers used the same /64 block: candidates."
    else:
        matches = search(
            "private_ip = {ip:String} OR pdp_ipv4 = {ip:String}", "ipv4 = toIPv4({ip:String})"
        )
        note = "Operators reuse private addresses for many phones: candidates only."
    identifies = kind == "PUBLIC_V6" or (kind == "PUBLIC_V4" and port is not None)
    certain = identifies and len(matches) == 1
    if identifies and len(matches) > 1:
        note = "More than one number fits: candidates. Try a smaller time tolerance."
    return {
        "ip": str(address), "port": port, "time": at, "kind": kind, "explanation": explanation,
        "certain": certain, "note": note, "matches": matches, "owner": ip_owner.lookup(str(address)),
    }


# ---- The other party of a direct call ---------------------------------------

@router.get("/counterparts")
def get_counterparts(case_id: str, tolerance_seconds: int = Query(60, ge=0, le=3600)):
    """Direct (phone to phone) connections: who was at the other end.

    matched: the other address belongs to a number of this case at that time.
    requests: the rest, as IP + port + time to ask the owning operator for."""
    client = get_clickhouse_client()
    rules = ", ".join(f"'{r}'" for r in DIRECT_RULES)
    params = {"case_id": case_id.strip(), "tol": tolerance_seconds}
    direct = f"""
        SELECT record_hash, {number_sql('msisdn')} AS number, app, event_time, dest_ip, dest_port
        FROM {EVENTS} WHERE case_id = {{case_id:String}} AND rule_id IN ({rules})
    """
    # IPv4 needs the port too: many phones share the address
    pairs = f"""
        SELECT d.record_hash AS record_hash, d.number AS number, d.app AS app, d.event_time AS event_time,
               d.dest_ip AS dest_ip, d.dest_port AS dest_port, o.number AS other
        FROM ({direct}) AS d
        INNER JOIN (
            SELECT {PUBLIC_ADDRESS} AS address, public_port, {number_sql('msisdn')} AS number,
                   session_start, session_end
            FROM {RAW}
            WHERE case_id = {{case_id:String}} AND address IN (SELECT dest_ip FROM ({direct}))
        ) AS o ON o.address = d.dest_ip
        WHERE o.number != d.number AND o.number != ''
          AND (position(d.dest_ip, ':') > 0 OR o.public_port = d.dest_port)
          AND d.event_time BETWEEN o.session_start - {{tol:UInt32}} AND o.session_end + {{tol:UInt32}}
    """
    matched = client.query(
        f"""
        SELECT number, other, groupUniqArray(app) AS apps, uniqExact(record_hash) AS connections,
               toString(min(event_time)) AS first_seen, toString(max(event_time)) AS last_seen,
               groupUniqArray(5)(concat(dest_ip, ' port ', toString(dest_port))) AS addresses
        FROM ({pairs}) GROUP BY number, other ORDER BY connections DESC LIMIT 1000
        """,
        parameters=params,
    ).named_results()
    requests = list(client.query(
        f"""
        SELECT dest_ip AS ip, dest_port AS port, {ip_owner.owner_sql('dest_ip', 'owner')} AS owner,
               toString(min(event_time)) AS time_from, toString(max(event_time)) AS time_to,
               count() AS connections, arraySort(groupUniqArray(20)(number)) AS numbers,
               groupUniqArray(app) AS apps
        FROM ({direct})
        WHERE record_hash NOT IN (SELECT record_hash FROM ({pairs}))
        GROUP BY ip, port ORDER BY owner, time_from LIMIT 5001
        """,
        parameters=params,
    ).named_results())
    return {
        "matched": list(matched), "requests": requests[:5000], "requests_truncated": len(requests) > 5000,
    }


@router.get("/relay-evidence")
def get_relay_evidence(case_id: str):
    """Numbers that used a relay several apps share, with the apps the same
    number contacted within 10 minutes: a hint at which app it was."""
    rules = ", ".join(f"'{r}'" for r in RELAY_RULES)
    client = get_clickhouse_client()
    params = {"case_id": case_id.strip()}
    relays = f"SELECT * FROM {EVENTS} WHERE case_id = {{case_id:String}} AND rule_id IN ({rules})"
    numbers = list(client.query(
        f"""SELECT msisdn, count() AS connections, toString(min(event_time)) AS first_seen,
                   toString(max(event_time)) AS last_seen, groupUniqArray(5)(dest_ip) AS addresses
            FROM ({relays}) GROUP BY msisdn ORDER BY connections DESC LIMIT 1000""",
        parameters=params,
    ).named_results())
    nearby = client.query(
        f"""SELECT r.msisdn AS msisdn, o.app AS app, uniqExact(r.record_hash) AS connections
            FROM (SELECT msisdn, event_time, record_hash FROM ({relays})) AS r
            INNER JOIN (
                SELECT msisdn, event_time, app FROM {EVENTS}
                WHERE case_id = {{case_id:String}} AND rule_id NOT IN ({rules}) AND confidence != 'LOW'
                  AND NOT startsWith(app, 'Unknown')
            ) AS o ON o.msisdn = r.msisdn
            WHERE abs(dateDiff('second', r.event_time, o.event_time)) <= 600
            GROUP BY msisdn, app ORDER BY connections DESC""",
        parameters=params,
    ).result_rows
    by_number: dict = {}
    for msisdn, app, connections in nearby:
        by_number.setdefault(msisdn, []).append({"app": app, "connections": connections})
    for row in numbers:
        row["nearby_apps"] = by_number.get(row["msisdn"], [])
    return {"numbers": numbers}
