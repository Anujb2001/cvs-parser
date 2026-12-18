"""Cell-tower master: import operator tower files and look up towers.

Not tied to a case. Each state's monthly file is upserted by CGI into the
PostgreSQL cell_towers table: new towers are added, existing ones updated
(location, status, site details), towers missing from a newer file are kept.
After an import, CDR / IPDR / GPRS records still without a location (or
located from an older version of the master) get their latitude/longitude.
"""

import asyncio
import logging
import os
import tempfile
from typing import List

from fastapi import APIRouter, File, HTTPException, UploadFile

from app.api.parse_tower_file import TowerParseResult, normalize_cgi, parse_tower_file
from app.core import database
from app.core.database import get_clickhouse_client
from app.core.tower_locations import TOWER_DICT, update_record_locations

logger = logging.getLogger(__name__)

router = APIRouter()

ACCEPTED_EXTENSIONS = (".xlsx", ".xls", ".xlsm", ".xlsb", ".ods", ".csv", ".txt")

TOWER_COLUMNS = [
    "cell_id",
    "operator",
    "circle",
    "town",
    "site_name",
    "site_address",
    "landmark",
    "latitude",
    "longitude",
    "azimuth",
    "status",
    "status_changed_at",
    "source_file",
]


def _parse_upload(contents: bytes, filename: str) -> TowerParseResult:
    suffix = os.path.splitext(filename)[1].lower()
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(contents)
        path = tmp.name
    try:
        return parse_tower_file(path, source_file=filename)
    finally:
        os.remove(path)


async def _upsert_towers(towers: List[dict]) -> dict:
    """Upsert into cell_towers in one transaction. Returns change counts."""
    async with database.postgres_pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                CREATE TEMP TABLE tmp_towers (
                    cell_id TEXT, operator TEXT, circle TEXT, town TEXT,
                    site_name TEXT, site_address TEXT, landmark TEXT,
                    latitude DOUBLE PRECISION, longitude DOUBLE PRECISION,
                    azimuth INT, status TEXT, status_changed_at TIMESTAMP,
                    source_file TEXT
                ) ON COMMIT DROP
                """
            )
            await conn.copy_records_to_table(
                "tmp_towers",
                records=[tuple(t[c] for c in TOWER_COLUMNS) for t in towers],
                columns=TOWER_COLUMNS,
            )
            # Changes against the current master, before it is overwritten
            changes = await conn.fetchrow(
                """
                SELECT
                    count(*) FILTER (WHERE c.latitude <> t.latitude
                                        OR c.longitude <> t.longitude) AS relocated,
                    count(*) FILTER (WHERE coalesce(c.status, '') <> t.status) AS status_changed
                FROM tmp_towers t JOIN cell_towers c USING (cell_id)
                """
            )
            not_in_file = await conn.fetchval(
                """
                SELECT count(*) FROM cell_towers c
                WHERE (c.operator, c.circle) IN (SELECT DISTINCT operator, circle FROM tmp_towers)
                  AND NOT EXISTS (SELECT 1 FROM tmp_towers t WHERE t.cell_id = c.cell_id)
                """
            )
            upserted = await conn.fetchrow(
                """
                WITH up AS (
                    INSERT INTO cell_towers AS c (
                        cell_id, operator, circle, town, site_name, site_address,
                        landmark, latitude, longitude, azimuth, status,
                        status_changed_at, source_file, geom,
                        first_imported_at, last_imported_at
                    )
                    SELECT cell_id, operator, circle, town, site_name, site_address,
                           landmark, latitude, longitude, azimuth, status,
                           status_changed_at, source_file,
                           ST_SetSRID(ST_MakePoint(longitude, latitude), 4326),
                           now(), now()
                    FROM tmp_towers
                    ON CONFLICT (cell_id) DO UPDATE SET
                        operator = EXCLUDED.operator,
                        circle = EXCLUDED.circle,
                        town = EXCLUDED.town,
                        site_name = EXCLUDED.site_name,
                        site_address = EXCLUDED.site_address,
                        landmark = EXCLUDED.landmark,
                        latitude = EXCLUDED.latitude,
                        longitude = EXCLUDED.longitude,
                        azimuth = EXCLUDED.azimuth,
                        status = EXCLUDED.status,
                        status_changed_at = EXCLUDED.status_changed_at,
                        source_file = EXCLUDED.source_file,
                        geom = EXCLUDED.geom,
                        last_imported_at = now()
                    RETURNING (xmax = 0) AS inserted
                )
                SELECT count(*) FILTER (WHERE inserted) AS added,
                       count(*) FILTER (WHERE NOT inserted) AS updated
                FROM up
                """
            )
    return {
        "added": upserted["added"],
        "updated": upserted["updated"],
        "relocated": changes["relocated"],
        "status_changed": changes["status_changed"],
        "kept_not_in_file": not_in_file,
    }


def _refresh_record_locations() -> dict:
    client = get_clickhouse_client()
    client.command(f"SYSTEM RELOAD DICTIONARY {TOWER_DICT}")
    return update_record_locations(client)


@router.post("/import")
async def import_tower_files(files: List[UploadFile] = File(...)):
    """Import one or more operator cell-tower files (xlsx / xls / csv)."""
    if database.postgres_pool is None:
        raise HTTPException(status_code=503, detail="PostgreSQL is not available.")

    results = []
    for upload in files:
        filename = upload.filename or "unnamed"
        try:
            if not filename.lower().endswith(ACCEPTED_EXTENSIONS):
                raise ValueError("Unsupported file type: use .xlsx, .xls or .csv.")
            contents = await upload.read()
            if not contents:
                raise ValueError("Uploaded file is empty.")
            # Reading a state file (~300k rows) takes ~15 s: keep it off the event loop
            parsed = await asyncio.to_thread(_parse_upload, contents, filename)
            if not parsed.towers:
                raise ValueError(
                    "No towers with a valid CGI and latitude/longitude found in the file."
                )
            changes = await _upsert_towers(parsed.towers)
            results.append(
                {
                    "filename": filename,
                    "status": "SUCCESS",
                    "sheet": parsed.sheet,
                    "rows_read": parsed.rows_read,
                    "towers": len(parsed.towers),
                    "recovered": parsed.recovered,
                    "duplicates": parsed.duplicates,
                    "rejected": parsed.rejected,
                    "rejected_examples": parsed.rejected_examples,
                    "operators": sorted({t["operator"] for t in parsed.towers}),
                    "circles": sorted({t["circle"] for t in parsed.towers if t["circle"]}),
                    **changes,
                }
            )
        except ValueError as e:
            results.append({"filename": filename, "status": "FAILED", "error": str(e)})
        except Exception as e:
            logger.exception("Tower import failed for %s", filename)
            results.append(
                {"filename": filename, "status": "FAILED", "error": f"{type(e).__name__}: {e}"}
            )
        finally:
            await upload.close()

    succeeded = [r for r in results if r["status"] == "SUCCESS"]
    if not succeeded:
        raise HTTPException(
            status_code=400,
            detail="; ".join(f"{r['filename']}: {r['error']}" for r in results),
        )

    try:
        records_located = await asyncio.to_thread(_refresh_record_locations)
        location_error = None
    except Exception as e:
        logger.exception("Updating record locations failed")
        records_located, location_error = {}, f"{type(e).__name__}: {e}"

    return {
        "status": "SUCCESS" if len(succeeded) == len(results) else "PARTIAL",
        "files": results,
        # Rows of each table being given a location (runs in the background)
        "records_located": records_located,
        "location_error": location_error,
    }


@router.get("/summary")
async def tower_summary():
    """Towers in the master per operator and circle."""
    if database.postgres_pool is None:
        raise HTTPException(status_code=503, detail="PostgreSQL is not available.")
    async with database.postgres_pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT operator, coalesce(circle, '') AS circle,
                   count(*) AS towers,
                   -- "DE-COMMISSIONED", "DECOMMISSIONED", "De commissioned", "INACTIVE"
                   count(*) FILTER (WHERE status ~* 'de[- ]?commission|inactive') AS decommissioned,
                   max(last_imported_at) AS last_imported_at,
                   (array_agg(source_file ORDER BY last_imported_at DESC))[1] AS last_file
            FROM cell_towers
            GROUP BY operator, circle
            ORDER BY operator, circle
            """
        )
    groups = [
        {
            "operator": r["operator"],
            "circle": r["circle"],
            "towers": r["towers"],
            "decommissioned": r["decommissioned"],
            "last_imported_at": r["last_imported_at"].isoformat() if r["last_imported_at"] else None,
            "last_file": r["last_file"],
        }
        for r in rows
    ]
    return {"total": sum(g["towers"] for g in groups), "groups": groups}


@router.get("/lookup/{cell_id}")
async def lookup_tower(cell_id: str):
    """One tower by CGI (case-insensitive)."""
    if database.postgres_pool is None:
        raise HTTPException(status_code=503, detail="PostgreSQL is not available.")
    async with database.postgres_pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT cell_id, operator, circle, town, site_name, site_address, landmark,
                   latitude, longitude, azimuth, status, status_changed_at,
                   source_file, first_imported_at, last_imported_at
            FROM cell_towers WHERE cell_id = $1
            """,
            normalize_cgi(cell_id),
        )
    if row is None:
        raise HTTPException(status_code=404, detail=f"Cell ID {cell_id} is not in the tower master.")
    return {
        k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in dict(row).items()
    }
