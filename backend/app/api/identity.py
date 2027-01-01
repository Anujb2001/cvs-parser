"""Phone numbers and IMEIs across CDR, IPDR and GPRS records of a case."""

from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query

from app.core.database import get_clickhouse_client
from app.core.grid import grid_result
from app.core.numbers import is_service_sql, normalize_imei, normalize_number
from app.core.records import GRID_COLUMNS, TIME_FILTER, parse_time, records_sql, with_apps

router = APIRouter()

MAX_GROUPS = 1000
MAX_MEMBERS = 100
MAX_TARGETS = 100


def _shared(case_id: str, key: str, member: str, minimum: int,
            time_from: Optional[str], time_to: Optional[str]) -> dict:
    """Values of `key` seen with at least `minimum` different values of `member`."""
    rows = get_clickhouse_client().query(
        f"""
        SELECT k AS value, count() AS members, sum(n) AS total,
               toString(min(first)) AS first_seen, toString(max(last)) AS last_seen,
               arraySlice(arraySort(x -> x.3, groupArray(
                   (m, n, toString(first), toString(last), providers, types, sources))), 1, {MAX_MEMBERS}) AS list
        FROM (
            SELECT {key} AS k, {member} AS m, count() AS n, min(ts) AS first, max(ts) AS last,
                   arraySort(groupUniqArray(provider)) AS providers,
                   arraySort(groupUniqArray(record_type)) AS types,
                   arraySort(groupUniqArray(source)) AS sources
            FROM ({records_sql()})
            WHERE imei14 != '' AND number != '' AND NOT {is_service_sql('raw_number')} AND {TIME_FILTER}
            GROUP BY k, m
        )
        GROUP BY k HAVING members >= {{minimum:UInt32}}
        ORDER BY members DESC, total DESC LIMIT {MAX_GROUPS + 1}
        """,
        parameters={
            "case_id": case_id.strip(), "minimum": minimum,
            "time_from": parse_time(time_from, "from"), "time_to": parse_time(time_to, "to"),
        },
    ).result_rows
    return {
        "groups": [
            {
                "value": r[0], "members": r[1], "records": r[2], "first_seen": r[3], "last_seen": r[4],
                "list": [
                    dict(zip(("value", "records", "first_seen", "last_seen", "operators",
                              "record_types", "source_types"), m))
                    for m in r[5]
                ],
            }
            for r in rows[:MAX_GROUPS]
        ],
        "truncated": len(rows) > MAX_GROUPS,
    }


@router.get("/shared-imeis")
def shared_imeis(
    case_id: str,
    minimum: int = Query(2, ge=2, le=1000),
    time_from: Optional[str] = Query(None, alias="from"),
    time_to: Optional[str] = Query(None, alias="to"),
):
    """Phones (IMEI, first 14 digits) used with two or more numbers."""
    return _shared(case_id, "imei14", "number", minimum, time_from, time_to)


@router.get("/shared-numbers")
def shared_numbers(
    case_id: str,
    minimum: int = Query(2, ge=2, le=1000),
    time_from: Optional[str] = Query(None, alias="from"),
    time_to: Optional[str] = Query(None, alias="to"),
):
    """Numbers used in two or more phones."""
    return _shared(case_id, "number", "imei14", minimum, time_from, time_to)


def _targets(values: List[str]) -> tuple:
    """(clean numbers, clean IMEIs) of typed or chosen values."""
    numbers, imeis = [], []
    for value in values:
        # 14 to 16 digits is an IMEI; phone numbers have at most 13
        imei, number = normalize_imei(value), normalize_number(value)
        if not imei and not number:
            raise HTTPException(
                400, f"'{value.strip()}' is not a mobile number (10 digits) or an IMEI (14 to 16 digits)."
            )
        found, clean = (imeis, imei) if imei else (numbers, number)
        if clean not in found:
            found.append(clean)
    if not numbers and not imeis:
        raise HTTPException(400, "Choose or enter at least one number.")
    if len(numbers) + len(imeis) > MAX_TARGETS:
        raise HTTPException(400, f"At most {MAX_TARGETS} numbers at once.")
    return numbers, imeis


@router.get("/profile")
def identity_profile(
    case_id: str,
    value: List[str] = Query(...),
    time_from: Optional[str] = Query(None, alias="from"),
    time_to: Optional[str] = Query(None, alias="to"),
):
    """Everything about one or more numbers or IMEIs: records per type, phones
    or numbers used, apps and busiest cells of each (`target`), and the records
    of all of them together for the Data Grid."""
    numbers, imeis = _targets(value)
    client = get_clickhouse_client()
    params = {
        "case_id": case_id.strip(), "numbers": numbers, "imeis": imeis,
        "time_from": parse_time(time_from, "from"), "time_to": parse_time(time_to, "to"),
    }
    is_number, is_imei = "has({numbers:Array(String)}, number)", "has({imeis:Array(String)}, imei14)"
    base = f"SELECT * FROM ({records_sql()}) WHERE ({is_number} OR {is_imei}) AND {TIME_FILTER}"
    # A record counts for its number and for its IMEI when both were asked for
    per_target = f"""
        SELECT *, arrayJoin(arrayFilter(x -> x != '',
            [if({is_number}, number, ''), if({is_imei}, imei14, '')])) AS target
        FROM ({base})"""

    def grouped(columns: str, group: str, where: str = "1", limit: int = 100) -> list:
        """The busiest `limit` groups of each target."""
        return list(client.query(
            f"""SELECT target, {columns}, count() AS records, toString(min(ts)) AS first_seen,
                       toString(max(ts)) AS last_seen
                FROM ({per_target}) WHERE {where} GROUP BY target, {group}
                ORDER BY target, records DESC LIMIT {limit} BY target""",
            parameters=params,
        ).named_results())

    # The phones of a number, or the numbers of a phone
    other = "if(has({numbers:Array(String)}, target), imei14, number)"
    apps = client.query(
        f"""SELECT r.target AS target, a.app AS app, a.category AS category, count() AS records,
                   toString(min(a.event_time)) AS first_seen, toString(max(a.event_time)) AS last_seen
            FROM (SELECT DISTINCT hash, target FROM ({per_target}) WHERE record_type = 'IPDR') AS r
            INNER JOIN (
                SELECT record_hash, app, category, event_time
                FROM forensic_logs.ipdr_app_events WHERE case_id = {{case_id:String}}
            ) AS a ON a.record_hash = r.hash
            GROUP BY target, app, category ORDER BY target, records DESC""",
        parameters=params,
    ).named_results()
    return {
        "targets": [{"kind": "NUMBER", "value": v} for v in numbers] + [{"kind": "IMEI", "value": v} for v in imeis],
        "by_type": grouped("record_type, source AS source_type", "record_type, source"),
        "linked": grouped(f"{other} AS value", "value", f"{other} != ''"),
        "cells": grouped("cell, any(lat) AS lat, any(lon) AS lon", "cell", "cell != ''", 20),
        "apps": list(apps),
        "events": grid_result(client, GRID_COLUMNS, with_apps(base), "ts", params),
    }
