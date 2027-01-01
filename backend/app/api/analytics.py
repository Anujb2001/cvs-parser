from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.database import get_clickhouse_client
from app.core.numbers import is_service_sql, normalize_imei
from app.core.records import parse_time, records_sql

router = APIRouter()


class MatrixQueryRequest(BaseModel):
    case_id: str
    cell_ids: List[str]
    time_start: str
    time_end: str
    # Towers a number must have been on. Default: all of them
    min_towers: Optional[int] = Field(None, ge=1)


@router.post("/matrix")
def tower_dump_matrix_intersect(req: MatrixQueryRequest):
    """Numbers seen on at least min_towers of the given cell towers in a time window.

    Searches the tower dumps (source_type = 'DUMP') in the CDR, IPDR and GPRS
    tables. Service numbers and SMS senders are left out.
    """
    # Operators differ in the case of hex cell IDs (Jio): compare lower-case.
    cell_ids = sorted({c.strip().lower() for c in req.cell_ids if c.strip()})
    if not cell_ids:
        raise HTTPException(status_code=400, detail="Provide at least one cell ID.")
    required = min(req.min_towers or len(cell_ids), len(cell_ids))

    rows = get_clickhouse_client().query(
        f"""
        SELECT number, uniqExact(cell) AS towers_matched, arraySort(groupUniqArray(cell)) AS towers,
               count() AS records, toString(min(ts)) AS first_seen, toString(max(ts)) AS last_seen
        FROM ({records_sql()})
        WHERE source = 'DUMP' AND cell IN {{cell_ids:Array(String)}}
          AND ts BETWEEN {{time_start:DateTime}} AND {{time_end:DateTime}}
          AND NOT {is_service_sql('raw_number')}
        GROUP BY number
        HAVING towers_matched >= {{required:UInt32}}
        ORDER BY towers_matched DESC, records DESC, number
        """,
        parameters={
            "case_id": req.case_id.strip(), "cell_ids": cell_ids, "required": required,
            "time_start": parse_time(req.time_start, "time_start"),
            "time_end": parse_time(req.time_end, "time_end"),
        },
    ).named_results()
    data = [{"msisdn": row.pop("number"), **row} for row in rows]
    return {
        "status": "SUCCESS", "min_towers": required, "towers_searched": len(cell_ids),
        "matched_count": len(data), "data": data,
    }


@router.get("/imei-swap/{imei}")
def get_sims_for_imei(imei: str, case_id: str):
    """BR-02: Hardware Swap - List all SIM cards used in one phone, in every record type."""
    clean = normalize_imei(imei)
    if not clean:
        raise HTTPException(status_code=400, detail="An IMEI has 14 to 16 digits.")
    rows = get_clickhouse_client().query(
        f"""
        SELECT number AS msisdn, provider AS operator, toString(min(ts)) AS first_seen,
               toString(max(ts)) AS last_seen, count() AS record_count,
               countIf(record_type = 'CDR') AS call_count
        FROM ({records_sql()})
        WHERE imei14 = {{imei:String}}
        GROUP BY msisdn, operator ORDER BY first_seen DESC
        """,
        parameters={"case_id": case_id.strip(), "imei": clean},
    ).named_results()
    return {"target_imei": clean, "sims_found": list(rows)}
