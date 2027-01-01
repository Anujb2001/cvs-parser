"""Area search: towers and phone numbers within a radius of a place.

A record stores the location of its cell, from the operator file or the tower
master, so the distance is measured on the records themselves. The tower list
comes from the master (PostGIS), plus cells only the records know.

radius is the place itself; buffer is a ring around it, because a phone is
somewhere in a tower's coverage, not at the tower. Every result says which.
"""

import asyncio
import math
from typing import List, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.api.parse_tower_file import normalize_cgi
from app.core import database
from app.core.database import get_clickhouse_client
from app.core.grid import grid_result
from app.core.numbers import is_service_sql, normalize_number
from app.core.records import GRID_COLUMNS, TIME_FILTER, parse_time, records_sql, with_apps
from app.core.tower_locations import TOWER_DICT

router = APIRouter()

EVENTS = "forensic_logs.ipdr_app_events"
MAX_NUMBERS = 2000
MAX_TOWERS = 20000
# "DE-COMMISSIONED", "DECOMMISSIONED", "INACTIVE", "OUT OF SERVICE"
OUT_OF_SERVICE = r"de[- ]?commission|inactive|not in service|out of service|down"


class RecordFilter(BaseModel):
    """The filters shared by the searches (SearchFilters.tsx). Empty = no filter."""

    case_id: str = Field(min_length=1)
    time_from: Optional[str] = None
    time_to: Optional[str] = None
    record_types: List[Literal["CDR", "IPDR", "GPRS"]] = []
    source_types: List[Literal["MOBILE", "DUMP", "APPDUMP"]] = []
    operators: List[str] = []
    apps: List[str] = []
    category: Optional[Literal["CALL", "MESSAGING"]] = None
    dest_ports: List[int] = []
    hide_service_numbers: bool = True

    def params(self) -> dict:
        return {
            "case_id": self.case_id.strip(),
            "time_from": parse_time(self.time_from, "from"),
            "time_to": parse_time(self.time_to, "to"),
            "source_types": list(self.source_types),
            "operators": [o.upper() for o in self.operators],
            "apps": self.apps,
            "category": self.category or "",
            "dest_ports": self.dest_ports,
        }

    def conditions(self) -> List[str]:
        """SQL conditions on records_sql(), without the service-number one."""
        found = [TIME_FILTER]
        if self.source_types:
            found.append("source IN {source_types:Array(String)}")
        if self.operators:
            found.append("provider IN {operators:Array(String)}")
        if self.dest_ports:
            found.append("destination_port IN {dest_ports:Array(UInt16)}")
        if self.apps or self.category:
            chosen = ["case_id = {case_id:String}"]
            if self.apps:
                chosen.append("app IN {apps:Array(String)}")
            if self.category:
                chosen.append("category = {category:String}")
            found.append(
                f"record_type = 'IPDR' AND hash IN (SELECT record_hash FROM {EVENTS} "
                f"WHERE {' AND '.join(chosen)})"
            )
        return found


class AreaRequest(RecordFilter):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    radius_m: float = Field(1000, gt=0, le=50000)
    buffer_m: float = Field(500, ge=0, le=20000)

    def params(self) -> dict:
        reach = self.radius_m + self.buffer_m
        # Box around the circle: a cheap first test before the exact distance
        dlat = reach / 110_000
        dlon = reach / (110_000 * max(0.1, math.cos(math.radians(self.lat))))
        return {
            **super().params(),
            "lat": self.lat, "lon": self.lon, "radius": self.radius_m, "reach": reach,
            "lat_min": self.lat - dlat, "lat_max": self.lat + dlat,
            "lon_min": self.lon - dlon, "lon_max": self.lon + dlon,
        }

    def records(self, extra: str = "1", service: Optional[bool] = None) -> str:
        """Records inside radius + buffer, with their distance. service: False
        leaves service numbers out, True keeps only them, None ignores it."""
        conditions = self.conditions() + [extra]
        if service is not None:
            conditions.append(("" if service else "NOT ") + is_service_sql("raw_number"))
        # The stored place first: most records are elsewhere. Those without one
        # can still get theirs from the tower master.
        in_box = (
            "(latitude IS NULL OR longitude IS NULL OR ("
            "latitude BETWEEN {lat_min:Float64} AND {lat_max:Float64} "
            "AND longitude BETWEEN {lon_min:Float64} AND {lon_max:Float64}))"
        )
        return f"""
            SELECT *, geoDistance(assumeNotNull(lon), assumeNotNull(lat), {{lon:Float64}}, {{lat:Float64}}) AS distance
            FROM ({records_sql(self.record_types, in_box)})
            WHERE lat BETWEEN {{lat_min:Float64}} AND {{lat_max:Float64}}
              AND lon BETWEEN {{lon_min:Float64}} AND {{lon_max:Float64}}
              AND distance <= {{reach:Float64}}
              AND {' AND '.join(conditions)}
        """


class AreaEventsRequest(AreaRequest):
    number: Optional[str] = None


class CentreRequest(BaseModel):
    case_id: str = ""
    cell_id: Optional[str] = None
    number: Optional[str] = None
    at: Optional[str] = None


def analysis_state(client, case_id: str) -> dict:
    """Whether app results exist for the case and include its newest records."""
    raw, last_ingested, events, analysed_at = client.query(
        f"""SELECT
              (SELECT count() FROM forensic_logs.ipdr_records WHERE case_id = {{case_id:String}}),
              (SELECT toString(max(ingested_at)) FROM forensic_logs.ipdr_records WHERE case_id = {{case_id:String}}),
              (SELECT count() FROM {EVENTS} WHERE case_id = {{case_id:String}}),
              (SELECT toString(max(analysed_at)) FROM {EVENTS} WHERE case_id = {{case_id:String}})""",
        parameters={"case_id": case_id},
    ).result_rows[0]
    return {
        "ipdr_records": raw,
        "analysed": events > 0,
        "stale": bool(events and last_ingested > analysed_at),
    }


async def _run(function, what: str):
    try:
        return await asyncio.to_thread(function)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"{what} failed: {type(e).__name__}: {e}")


@router.post("/centre")
async def find_centre(req: CentreRequest):
    """Coordinates of a cell ID, or of a phone number at (or nearest to) a time."""
    if req.cell_id and req.cell_id.strip():
        cell = normalize_cgi(req.cell_id)

        def by_cell():
            return get_clickhouse_client().query(
                f"""SELECT coalesce(
                        dictGetOrNull('{TOWER_DICT}', 'latitude', tuple({{cell:String}})),
                        (SELECT any(lat) FROM ({records_sql()}) WHERE cell = {{cell:String}} AND lat IS NOT NULL)
                    ), coalesce(
                        dictGetOrNull('{TOWER_DICT}', 'longitude', tuple({{cell:String}})),
                        (SELECT any(lon) FROM ({records_sql()}) WHERE cell = {{cell:String}} AND lon IS NOT NULL)
                    )""",
                parameters={"cell": cell, "case_id": req.case_id.strip()},
            ).result_rows[0]

        lat, lon = await _run(by_cell, "Cell lookup")
        if lat is None or lon is None:
            raise HTTPException(404, f"The location of cell {req.cell_id} is not known.")
        return {"lat": lat, "lon": lon, "label": f"Cell {cell}"}

    number = normalize_number(req.number or "")
    if not number:
        raise HTTPException(400, "Enter a cell ID, or a mobile number with at least 10 digits.")
    at = parse_time(req.at, "time")
    order = "abs(dateDiff('second', ts, {at:DateTime}))" if at else "ts DESC"

    def by_number():
        return get_clickhouse_client().query(
            f"""SELECT lat, lon, toString(ts), cell FROM ({records_sql()})
                WHERE number = {{number:String}} AND lat IS NOT NULL AND lon IS NOT NULL
                ORDER BY {order} LIMIT 1""",
            parameters={"number": number, "case_id": req.case_id.strip(), **({"at": at} if at else {})},
        ).result_rows

    rows = await _run(by_number, "Location lookup")
    if not rows:
        raise HTTPException(404, f"No record of {number} with a known location in this case.")
    lat, lon, seen, cell = rows[0]
    return {"lat": lat, "lon": lon, "label": f"{number} on {seen} (cell {cell})"}


@router.post("/towers")
async def area_towers(req: AreaRequest):
    """Every tower cell within radius + buffer, nearest first, with the number
    of records the case has on it (after the filters)."""
    if database.postgres_pool is None:
        raise HTTPException(503, "PostgreSQL is not available.")
    params = req.params()
    async with database.postgres_pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT cell_id AS cell, operator, circle, town, site_name,
                   coalesce(nullif(site_address, ''), landmark) AS address,
                   latitude AS lat, longitude AS lon, azimuth, status,
                   coalesce(status ~* '{OUT_OF_SERVICE}', false) AS out_of_service,
                   ST_Distance(geom::geography, ST_SetSRID(ST_MakePoint($1, $2), 4326)::geography) AS distance
            FROM cell_towers
            WHERE ST_DWithin(geom::geography, ST_SetSRID(ST_MakePoint($1, $2), 4326)::geography, $3)
              AND (cardinality($4::text[]) = 0 OR operator = ANY($4::text[]))
            ORDER BY distance LIMIT $5
            """,
            req.lon, req.lat, params["reach"], params["operators"], MAX_TOWERS + 1,
        )
    used = await _run(
        lambda: get_clickhouse_client().query(
            f"""SELECT cell, count(), uniqExact(number), any(lat), any(lon), min(distance), any(provider)
                FROM ({req.records()}) WHERE cell != '' GROUP BY cell""",
            parameters=params,
        ).result_rows,
        "Tower search",
    )
    records = {r[0]: r for r in used}
    towers = []
    for row in rows[:MAX_TOWERS]:
        tower = dict(row)
        hit = records.pop(tower["cell"], None)
        tower.update(in_master=True, records=hit[1] if hit else 0, numbers=hit[2] if hit else 0)
        towers.append(tower)
    # Cells only known from the coordinates in an operator file
    for cell, n, numbers, lat, lon, distance, operator in records.values():
        towers.append({
            "cell": cell, "operator": operator, "circle": None, "town": None, "site_name": None,
            "address": None, "lat": lat, "lon": lon, "azimuth": None, "status": None,
            "out_of_service": False, "distance": distance, "in_master": False,
            "records": n, "numbers": numbers,
        })
    for tower in towers:
        tower["distance"] = round(tower["distance"])
        tower["ring"] = "INSIDE" if tower["distance"] <= req.radius_m else "BUFFER"
    towers.sort(key=lambda t: (t["distance"], t["cell"]))
    return {"towers": towers, "truncated": len(rows) > MAX_TOWERS}


@router.post("/numbers")
async def area_numbers(req: AreaRequest):
    """Phone numbers seen in the area, with their apps and public IP addresses."""
    return await _run(lambda: _area_numbers(req), "Area search")


def _area_numbers(req: AreaRequest) -> dict:
    client = get_clickhouse_client()
    params = req.params()
    base = req.records(service=False if req.hide_service_numbers else None)
    rows = list(
        client.query(
            f"""
            SELECT if(number = '', raw_number, number) AS phone,
                   count() AS records, uniqExact(cell) AS cells,
                   toString(min(ts)) AS first_seen, toString(max(ts)) AS last_seen,
                   round(min(distance)) AS nearest_m,
                   if(nearest_m <= {{radius:Float64}}, 'INSIDE', 'BUFFER') AS ring,
                   groupUniqArrayIf(10)(imei14, imei14 != '') AS imeis,
                   arraySort(groupUniqArray(provider)) AS operators,
                   arraySort(groupUniqArray(source)) AS sources,
                   arraySort(groupUniqArray(record_type)) AS record_types,
                   count() OVER () AS total_numbers
            FROM ({base}) GROUP BY phone
            ORDER BY ring = 'INSIDE' DESC, records DESC, phone LIMIT {MAX_NUMBERS}
            """,
            parameters=params,
        ).named_results()
    )
    total = rows[0]["total_numbers"] if rows else 0
    numbers = {}
    for row in rows:
        row.pop("total_numbers")
        numbers[row["phone"]] = {**row, "apps": []}

    app_filter = ["case_id = {case_id:String}"]
    if req.apps:
        app_filter.append("app IN {apps:Array(String)}")
    if req.category:
        app_filter.append("category = {category:String}")
    apps = client.query(
        f"""
        SELECT phone, app, category, count() AS records,
               toString(min(event_time)) AS first_seen, toString(max(event_time)) AS last_seen,
               multiIf(has(groupUniqArray(confidence), 'HIGH'), 'HIGH',
                       has(groupUniqArray(confidence), 'MEDIUM'), 'MEDIUM', 'LOW') AS confidence,
               -- the latest connections that have a public address
               arraySlice(arrayReverseSort(groupArrayIf(
                   (toString(event_time), public_ip, public_port, dest_ip, dest_port), public_ip != '')), 1, 5
               ) AS connections
        FROM (
            SELECT if(r.number = '', r.raw_number, r.number) AS phone, e.app AS app,
                   e.category AS category, toString(e.confidence) AS confidence, e.event_time AS event_time,
                   e.public_ip AS public_ip, e.public_port AS public_port,
                   e.dest_ip AS dest_ip, e.dest_port AS dest_port
            FROM (SELECT * FROM {EVENTS} WHERE {' AND '.join(app_filter)}) AS e
            INNER JOIN (SELECT DISTINCT hash, number, raw_number FROM ({base}) WHERE record_type = 'IPDR') AS r
                ON r.hash = e.record_hash
        )
        GROUP BY phone, app, category ORDER BY records DESC
        """,
        parameters=params,
    ).named_results()
    for app in apps:
        owner = numbers.get(app.pop("phone"))
        if owner is not None:
            app["connections"] = [
                dict(zip(("time", "public_ip", "public_port", "dest_ip", "dest_port"), c))
                for c in app["connections"]
            ]
            owner["apps"].append(app)

    # What the list leaves out: said on the screen, never silently dropped
    unlocated = client.query(
        f"SELECT count(), uniqExact(number) FROM ({records_sql(req.record_types)}) "
        f"WHERE (lat IS NULL OR lon IS NULL) AND {' AND '.join(req.conditions())}",
        parameters=params,
    ).result_rows[0]
    hidden = 0
    if req.hide_service_numbers:
        hidden = client.query(
            f"SELECT uniqExact(raw_number) FROM ({req.records(service=True)})", parameters=params
        ).result_rows[0][0]
    return {
        "numbers": list(numbers.values()),
        "total_numbers": total,
        "unlocated_records": unlocated[0],
        "unlocated_numbers": unlocated[1],
        "hidden_service_numbers": hidden,
        "analysis": analysis_state(client, params["case_id"]),
    }


@router.post("/events")
async def area_events(req: AreaEventsRequest):
    """The records in the area, of one number or all, for the Data Grid."""
    params = req.params()
    extra = "1"
    if req.number:
        params["number"] = normalize_number(req.number) or req.number.strip()
        extra = "(number = {number:String} OR raw_number = {number:String})"
    service = False if req.hide_service_numbers and not req.number else None
    columns = GRID_COLUMNS[:1] + [("distance_m", "round(distance)")] + GRID_COLUMNS[1:]
    return await _run(
        lambda: grid_result(
            get_clickhouse_client(), columns, with_apps(req.records(extra, service)), "ts, number", params
        ),
        "Area search",
    )


@router.get("/filter-options")
async def filter_options(case_id: str):
    """Operators and apps found in the case, for the tick boxes."""
    def load():
        client = get_clickhouse_client()
        params = {"case_id": case_id.strip()}
        operators = client.query(
            f"SELECT DISTINCT provider FROM ({records_sql()}) ORDER BY provider", parameters=params
        ).result_rows
        apps = client.query(
            f"SELECT app, count() AS n FROM {EVENTS} WHERE case_id = {{case_id:String}} "
            "GROUP BY app ORDER BY n DESC",
            parameters=params,
        ).result_rows
        return {"operators": [r[0] for r in operators], "apps": [r[0] for r in apps],
                "analysis": analysis_state(client, params["case_id"])}

    return await _run(load, "Loading the filters")
