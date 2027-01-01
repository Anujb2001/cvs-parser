"""CDR, IPDR and GPRS records of a case as one table, for searches across all three.

Which number a CDR row is about (its cell, IMEI and location):
    Airtel / Vi   caller_id is always that number ("Target No" / "A Party").
    Jio           caller_id is the calling party, so on incoming calls and
                  SMS (VOICE_IN / SMS_IN) the number is receiver_id.
"""

from datetime import datetime
from typing import List, Optional, Sequence

from fastapi import HTTPException

from app.core.numbers import number_sql, imei14_sql
from app.core.tower_locations import TOWER_DICT

RECORD_TYPES = ("CDR", "IPDR", "GPRS")

CDR_SUBJECT = "if(operator = 'JIO' AND call_type IN ('VOICE_IN', 'SMS_IN'), receiver_id, caller_id)"
CDR_OTHER = "if(operator = 'JIO' AND call_type IN ('VOICE_IN', 'SMS_IN'), caller_id, receiver_id)"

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


def located(cell: str, column: str) -> str:
    """Stored coordinate, or the tower master's when the record has none yet
    (e.g. the background location update after a tower import is still running)."""
    # if(), not coalesce(): only if() skips the lookup for records that have one
    return (
        f"if({column} IS NOT NULL, {column}, "
        f"dictGetOrNull('{TOWER_DICT}', '{column}', tuple({cell})))"
    )


def _select(record_type: str, raw_filter: str) -> str:
    if record_type == "CDR":
        cell = "lower(if(cell_id != '', cell_id, first_cgi))"
        subject, ts, other = CDR_SUBJECT, "call_timestamp", CDR_OTHER
        activity, duration = "toString(call_type)", "duration"
        dest, dest_port, public, public_port = "''", "toUInt16(0)", "''", "toUInt16(0)"
    elif record_type == "IPDR":
        cell, subject, ts, other = "lower(cell_id)", "msisdn", "event_time", "''"
        activity = "'DATA'"
        duration = "toUInt32(greatest(dateDiff('second', session_start, session_end), 0))"
        dest, dest_port, public, public_port = DEST_ADDRESS, "dest_port", PUBLIC_ADDRESS, "public_port"
    else:
        cell, subject, ts, other = "lower(cgi)", "msisdn", "session_start", "''"
        activity = "'DATA'"
        duration = "toUInt32(greatest(dateDiff('second', session_start, session_end), 0))"
        dest, dest_port = "ifNull(toString(destination_ip), '')", "destination_port"
        public = "ifNull(toString(translated_ip), ifNull(toString(ipv6), ''))"
        public_port = "translated_port"
    return f"""
        SELECT '{record_type}' AS record_type, toString(source_type) AS source,
               toString(operator) AS provider, {subject} AS raw_number,
               {number_sql(subject)} AS number, {ts} AS ts, {duration} AS seconds,
               {activity} AS activity, {other} AS other_party,
               {dest} AS destination, {dest_port} AS destination_port,
               {public} AS public_address, {public_port} AS public_address_port,
               {cell} AS cell,
               {located(cell, 'latitude')} AS lat, {located(cell, 'longitude')} AS lon,
               imei AS imei_raw, {imei14_sql('imei')} AS imei14,
               file_id AS file, record_hash AS hash
        FROM forensic_logs.{record_type.lower()}_records
        WHERE case_id = {{case_id:String}} AND {raw_filter}
    """


def records_sql(record_types: Optional[Sequence[str]] = None, raw_filter: str = "1") -> str:
    """All records of the case, one row each. Needs the parameter case_id.

    raw_filter: a cheap condition on columns that all three tables have, tested
    before the other columns are read and computed."""
    chosen = [t for t in RECORD_TYPES if not record_types or t in record_types]
    return " UNION ALL ".join(_select(t, raw_filter) for t in chosen)


TIME_FILTER = (
    "({time_from:Nullable(DateTime)} IS NULL OR ts >= {time_from:Nullable(DateTime)}) "
    "AND ({time_to:Nullable(DateTime)} IS NULL OR ts <= {time_to:Nullable(DateTime)})"
)

GRID_COLUMNS: List[tuple] = [
    ("time", "toString(ts)"), ("number", "number"), ("record_type", "record_type"),
    ("source_type", "source"), ("operator", "provider"), ("activity", "activity"),
    ("other_party", "other_party"), ("app", "app"), ("confidence", "confidence"),
    ("dest_ip", "destination"), ("dest_port", "destination_port"),
    ("public_ip", "public_address"), ("public_port", "public_address_port"),
    ("duration", "seconds"), ("imei", "imei_raw"), ("cell_id", "cell"),
    ("latitude", "lat"), ("longitude", "lon"), ("file_id", "file"),
]


def with_apps(records: str) -> str:
    """Add the calling / messaging app found by the IPDR analysis to each row."""
    return f"""
        SELECT r.*, a.app AS app, a.confidence AS confidence
        FROM ({records}) AS r
        LEFT ANY JOIN (
            SELECT record_hash, toString(app) AS app, toString(confidence) AS confidence
            FROM forensic_logs.ipdr_app_events WHERE case_id = {{case_id:String}}
        ) AS a ON a.record_hash = r.hash
    """


def parse_time(value: Optional[str], name: str) -> Optional[str]:
    """Accept 'YYYY-MM-DD', 'YYYY-MM-DD HH:MM[:SS]' or the HTML 'YYYY-MM-DDTHH:MM'."""
    if not value:
        return None
    text = value.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    raise HTTPException(status_code=400, detail=f"{name}: use YYYY-MM-DD or YYYY-MM-DD HH:MM.")
