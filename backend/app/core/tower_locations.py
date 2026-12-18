"""Latitude/longitude for CDR, IPDR and GPRS records from the cell-tower master.

The master list lives in PostgreSQL (cell_towers). ClickHouse reads it through
the dictionary below, which app.core.schema creates on startup and the tower
import reloads after every upsert.

location_source on a record says where its coordinates came from:
    'FILE'      the operator file had them (e.g. Airtel "First CGI Lat/Long")
    'TOWER_DB'  looked up in the tower master by cell ID
    ''          not found yet; filled in when a tower file with that cell arrives
"""

import logging
from typing import Dict, Iterable, Tuple

import pandas as pd

from app.api.parse_tower_file import LAT_MAX, LAT_MIN, LON_MAX, LON_MIN

logger = logging.getLogger(__name__)

TOWER_DICT = "forensic_logs.cell_towers_dict"

# Record table -> its cell ID column
LOCATED_TABLES = {
    "forensic_logs.cdr_records": "cell_id",
    "forensic_logs.ipdr_records": "cell_id",
    "forensic_logs.gprs_records": "cgi",
}


def lookup_tower_locations(client, cell_ids: Iterable[str]) -> Dict[str, Tuple[float, float]]:
    """Map lower-case cell IDs to (latitude, longitude) for those in the master."""
    cells = sorted({c for c in cell_ids if c})
    if not cells:
        return {}
    result = client.query(
        f"""
        SELECT cell,
               dictGet('{TOWER_DICT}', 'latitude', tuple(cell)),
               dictGet('{TOWER_DICT}', 'longitude', tuple(cell))
        FROM (SELECT arrayJoin({{cells:Array(String)}}) AS cell)
        WHERE dictHas('{TOWER_DICT}', tuple(cell))
        """,
        parameters={"cells": cells},
    )
    return {row[0]: (row[1], row[2]) for row in result.result_rows}


def fill_locations(client, df: pd.DataFrame, cell_col: str) -> Dict[str, int]:
    """Set latitude, longitude and location_source on parsed records in place.

    Coordinates from the operator file are kept when they are valid; the rest
    are looked up by cell ID. Returns how many rows got each source.
    """
    lat = pd.to_numeric(df.get("latitude"), errors="coerce")
    lon = pd.to_numeric(df.get("longitude"), errors="coerce")
    from_file = lat.between(LAT_MIN, LAT_MAX) & lon.between(LON_MIN, LON_MAX)
    lat, lon = lat.where(from_file), lon.where(from_file)
    source = pd.Series("", index=df.index).where(~from_file, "FILE")

    cells = df[cell_col].fillna("").astype(str).str.strip().str.lower()
    need = ~from_file & (cells != "")
    if need.any():
        try:
            found = lookup_tower_locations(client, cells[need])
        except Exception as e:  # missing dictionary or Postgres down: ingest anyway
            logger.warning("Tower location lookup failed (%s): %s", type(e).__name__, e)
            found = {}
        hit = need & cells.isin(found.keys())
        lat[hit] = cells[hit].map(lambda c: found[c][0])
        lon[hit] = cells[hit].map(lambda c: found[c][1])
        source[hit] = "TOWER_DB"

    # Nullable(Float64): send None, not NaN
    df["latitude"] = lat.astype(object).where(lat.notna(), None)
    df["longitude"] = lon.astype(object).where(lon.notna(), None)
    df["location_source"] = source
    return {
        "from_file": int((source == "FILE").sum()),
        "from_tower_db": int((source == "TOWER_DB").sum()),
        "missing": int((source == "").sum()),
    }


def _located_condition(cell_col: str) -> str:
    """Rows whose location should come from the master: none yet, or taken from
    the master earlier and since changed there. File coordinates are never touched."""
    key = f"tuple(lower({cell_col}))"
    return f"""
        {cell_col} != ''
        AND location_source != 'FILE'
        AND dictHas('{TOWER_DICT}', {key})
        AND (latitude IS NULL
             OR latitude != dictGet('{TOWER_DICT}', 'latitude', {key})
             OR longitude != dictGet('{TOWER_DICT}', 'longitude', {key}))
    """


def update_record_locations(client) -> Dict[str, int]:
    """After a tower import: fill or correct coordinates of stored records.

    Runs one ALTER TABLE ... UPDATE per table that has rows to change. The
    mutation runs in the background; the counts say how many rows it covers.
    """
    counts: Dict[str, int] = {}
    for table, cell_col in LOCATED_TABLES.items():
        name = table.split(".")[1].replace("_records", "")
        condition = _located_condition(cell_col)
        n = client.query(f"SELECT count() FROM {table} WHERE {condition}").result_rows[0][0]
        counts[name] = int(n)
        if n:
            key = f"tuple(lower({cell_col}))"
            client.command(
                f"""
                ALTER TABLE {table} UPDATE
                    latitude = dictGet('{TOWER_DICT}', 'latitude', {key}),
                    longitude = dictGet('{TOWER_DICT}', 'longitude', {key}),
                    location_source = 'TOWER_DB'
                WHERE {condition}
                """,
                settings={"allow_nondeterministic_mutations": 1},
            )
    return counts
