"""Import and searches against a real ClickHouse, with made-up data.

Writes records (case IDs starting with PYTEST-), so it only runs when asked:
    RUN_DB_TESTS=1 pytest tests/test_searches_db.py
Use a test database, not the station's."""

import os
import uuid
from contextlib import asynccontextmanager

import pytest

if os.environ.get("RUN_DB_TESTS") != "1":
    pytest.skip("set RUN_DB_TESTS=1 to run against a test database", allow_module_level=True)

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import analytics, area, cases, identity, ipdr, locations
from app.core import database
from app.core.database import get_clickhouse_client
from app.core.importer import import_file
from app.core.schema import apply_clickhouse_migrations

HEADER = (
    "MSISDN_userID,IMEI,IMSI,Downlink_Vol,Uplink_Vol,Event_Start_Time,Session_Start_Time,Session_End_Time,"
    "Pre_Post,Roaming_Circle,ICR_Operator_Name,Home_Circle,Source_Public_IPv4,Source_Public_IPv6,"
    "Source_Public_Port,Destination_IP4,Destination_IP6,Destination_Port,Source_Private_IPV4,"
    "Source_Handset_Port,Duration,Charging_ID,Access_Point_Name,PACO_GW_IP,2g/4g/5g,CGI Latitude,CGI Longitude,CGI\n"
)
A, B, C = "9876500001", "9876500002", "9876500003"
IMEI_A, IMEI_B = "350000000000601", "350000000000777"
LAT, LON = 28.60, 77.20
METRE = 1 / 111_195  # degrees of latitude


def row(number, event="00:06:06", ip="106.219.10.7", port=40000, v6="", dst="151.101.65.44", dport=443,
        imei=IMEI_A, metres=0, cell="404-10-1-1", start="00:00:00", end="00:30:00", lat=None):
    day = "01-Jun-2026 "
    lat = LAT + metres * METRE if lat is None else lat
    return (
        f"{number},{imei},404100000000001,10,20,{day}{event},{day}{start},{day}{end},Pre,DELHI,,DELHI,"
        f"{ip},{v6},{port},{dst},,{dport},10.0.0.1,{port},1800,1,airtelgprs.com,10.0.0.2,4G,{lat},{LON},{cell}\n"
    )


@pytest.fixture(scope="module")
def client():
    apply_clickhouse_migrations()

    @asynccontextmanager
    async def lifespan(_):
        await database.init_postgres_pool()
        yield
        await database.postgres_pool.close()

    app = FastAPI(lifespan=lifespan)
    app.include_router(area.router, prefix="/area")
    app.include_router(cases.router, prefix="/cases")
    app.include_router(identity.router, prefix="/identity")
    app.include_router(ipdr.router, prefix="/ipdr")
    app.include_router(locations.router, prefix="/locations")
    app.include_router(analytics.router, prefix="/analytics")
    with TestClient(app) as c:
        yield c


@pytest.fixture
def case(tmp_path):
    """load(rows) imports rows into a case of its own, removed afterwards."""
    case_id = f"PYTEST-{uuid.uuid4().hex[:12]}"

    def load(*rows, source_type="DUMP"):
        path = tmp_path / f"{uuid.uuid4().hex}.csv"
        path.write_text("BHARTI AIRTEL LTD\n\n" + HEADER + "".join(rows))
        return import_file(str(path), path.name, case_id, "IPDR", "AIRTEL", source_type, uuid.uuid4().hex)

    load.id = case_id
    yield load
    for table in ("ipdr_records", "ipdr_app_events"):
        get_clickhouse_client().command(
            f"DELETE FROM forensic_logs.{table} WHERE case_id = {{c:String}}",
            parameters={"c": case_id}, settings={"lightweight_deletes_sync": 0},
        )


def area_numbers(client, case_id, **extra):
    body = {"case_id": case_id, "lat": LAT, "lon": LON, "radius_m": 1000, "buffer_m": 500, **extra}
    res = client.post("/area/numbers", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def test_overlapping_files(case):
    one, two, three = row(A), row(A, event="00:07:00"), row(A, event="00:08:00")
    first = case(one, two, two)
    assert (first["rows_in_file"], first["rows_ingested"], first["repeats_in_file"]) == (3, 2, 1)
    second = case(two, three)
    assert (second["rows_ingested"], second["duplicates_ignored"]) == (1, 1)
    assert case(one, two, three)["rows_ingested"] == 0


def test_same_session_different_time_is_kept(case):
    """Connections of one session differ only in their own time and port."""
    assert case(row(A), row(A, event="00:06:07"), row(A, port=40001))["rows_ingested"] == 3


def test_empty_public_address_gives_a_warning(case):
    warnings = " ".join(case(row(A, ip="", port=""))["warnings"])
    assert "public IP address" in warnings and "public port" in warnings


def test_area_edges(client, case):
    case(
        row(A, metres=990, cell="404-10-1-1"),
        row(B, metres=1010, cell="404-10-1-2"),
        row(C, metres=1510, cell="404-10-1-3"),
        row("9876500004", cell="404-10-999999-1", lat=""),
        row("12345", metres=10),
    )
    found = area_numbers(client, case.id)
    assert {x["phone"]: x["ring"] for x in found["numbers"]} == {A: "INSIDE", B: "BUFFER"}
    assert (found["unlocated_records"], found["hidden_service_numbers"]) == (1, 1)
    shown = area_numbers(client, case.id, hide_service_numbers=False, buffer_m=0)
    assert {x["phone"] for x in shown["numbers"]} == {A, "12345"}


def test_area_filters(client, case):
    case(row(A, dport=3478), row(B, event="00:20:00"))
    assert [x["phone"] for x in area_numbers(client, case.id, dest_ports=[3478])["numbers"]] == [A]
    late = area_numbers(client, case.id, time_from="2026-06-01T00:10", time_to="2026-06-01T00:30")
    assert [x["phone"] for x in late["numbers"]] == [B]
    assert area_numbers(client, case.id, source_types=["MOBILE"])["numbers"] == []
    assert area_numbers(client, case.id, operators=["JIO"])["numbers"] == []


def test_area_events_of_one_number(client, case):
    case(row(A), row(B))
    body = {"case_id": case.id, "lat": LAT, "lon": LON, "number": "91" + A}
    assert client.post("/area/events", json=body).json()["total_rows"] == 1


def resolve(client, case_id, ip="106.219.10.7", port=None, time="2026-06-01 00:10:00"):
    params = {"case_id": case_id, "ip": ip, "time": time, **({"port": port} if port else {})}
    return client.get("/ipdr/resolve", params=params).json()


def test_resolve_needs_port_and_time(client, case):
    case(row(A, port=40000), row(B, port=50000, imei=IMEI_B))
    with_port = resolve(client, case.id, port=50000)
    assert with_port["certain"] and [m["number"] for m in with_port["matches"]] == [B]
    without = resolve(client, case.id)
    assert not without["certain"] and len(without["matches"]) == 2
    assert resolve(client, case.id, port=50000, time="2026-06-01 05:00:00")["matches"] == []


def test_resolve_ipv6(client, case):
    case(row(A, ip="", v6="2001:4900:1:2:3:4:5:6"))
    exact = resolve(client, case.id, ip="2001:4900:1:2:3:4:5:6")
    assert exact["certain"] and exact["matches"][0]["number"] == A
    block = resolve(client, case.id, ip="2001:4900:1:2::9")
    assert not block["certain"] and block["matches"][0]["number"] == A


def test_shared_imei_and_number(client, case):
    # The same phone, once with 15 and once with 16 digits
    case(row(A), row(B, imei=IMEI_A[:14] + "99"), row(A, imei="866012345678901", event="00:09:00"))
    by_imei = client.get("/identity/shared-imeis", params={"case_id": case.id}).json()["groups"]
    assert [(g["value"], {m["value"] for m in g["list"]}) for g in by_imei] == [(IMEI_A[:14], {A, B})]
    by_number = client.get("/identity/shared-numbers", params={"case_id": case.id}).json()["groups"]
    assert [g["value"] for g in by_number] == [A]
    profile = client.get("/identity/profile", params={"case_id": case.id, "value": IMEI_A}).json()
    assert profile["targets"][0]["kind"] == "IMEI" and {x["value"] for x in profile["linked"]} == {A, B}


def test_profile_of_several(client, case):
    case(row(A), row(A, event="00:07:00"), row(B, imei=IMEI_B), row(C, imei="866012345678901"))
    found = client.get("/identity/profile", params={"case_id": case.id, "value": ["0" + A, "91" + B, A, IMEI_A]}).json()
    assert [t["value"] for t in found["targets"]] == [A, B, IMEI_A[:14]]
    # A's records count for A and for A's phone, but are listed once
    assert {t["target"]: t["records"] for t in found["by_type"]} == {A: 2, B: 1, IMEI_A[:14]: 2}
    assert {(t["target"], t["value"]) for t in found["linked"]} == {
        (A, IMEI_A[:14]), (B, IMEI_B[:14]), (IMEI_A[:14], A)}
    assert found["events"]["total_rows"] == 3
    res = client.get("/identity/profile", params={"case_id": case.id, "value": [A, "12"]})
    assert res.status_code == 400 and "'12'" in res.json()["detail"]


def test_suspects_are_not_dump_numbers(client, case):
    case(row(A), row("91" + A, event="00:07:00"), source_type="MOBILE")
    case(row(A, event="00:08:00"), row(B))
    suspects = client.get("/cases/suspects", params={"case_id": case.id}).json()["suspects"]
    assert [(s["number"], s["records"]) for s in suspects] == [(A, {"IPDR": 2})]


def test_cases(client, case):
    new = f"{case.id} / 27"
    listed = lambda: {c["case_id"]: c for c in client.get("/cases").json()["cases"]}  # noqa: E731
    assert case.id not in listed()
    case(row(A))  # a case that only exists through its file
    assert listed()[case.id]["records"] == {"IPDR": 1}
    try:
        assert client.post("/cases", json={"case_id": f"  {new} ", "title": ""}).status_code == 201
        assert listed()[new]["title"] is None and listed()[new]["records"] == {}
        for taken in (new.lower(), case.id.lower()):
            assert client.post("/cases", json={"case_id": taken}).status_code == 409
        for bad in ("  ", "x" * 51):
            assert client.post("/cases", json={"case_id": bad}).status_code == 400
    finally:
        client.portal.call(lambda: database.postgres_pool.execute("DELETE FROM cases WHERE case_id = $1", new))


def test_common_places(client, case):
    case(row(A), row(B, event="00:16:00"), row(C, event="03:00:00"))
    body = {"case_id": case.id, "numbers": [A, B, C], "window_minutes": 15}
    found = client.post("/locations/common", json=body).json()
    assert [(m["number_a"], m["number_b"]) for m in found["meetings"]] == [(A, B)]
    assert found["places"][0]["numbers"] == [A, B, C]


def test_matrix_minimum(client, case):
    case(row(A), row(A, cell="404-10-1-2"), row(B))
    body = {
        "case_id": case.id, "cell_ids": ["404-10-1-1", "404-10-1-2"],
        "time_start": "2026-06-01 00:00:00", "time_end": "2026-06-02 00:00:00",
    }
    assert [x["msisdn"] for x in client.post("/analytics/matrix", json=body).json()["data"]] == [A]
    both = client.post("/analytics/matrix", json={**body, "min_towers": 1}).json()
    assert [x["msisdn"] for x in both["data"]] == [A, B]


def test_counterpart_in_the_case(client, case):
    """A calls B directly: B's public address is A's destination."""
    case(
        row(A, dst="106.219.10.20", dport=45000, port=41000),
        row(B, ip="106.219.10.20", port=45000, imei=IMEI_B),
        row(C, dst="106.219.10.21", dport=45001, port=42000),
    )
    assert client.post("/ipdr/analyse", json={"case_id": case.id}).status_code == 200
    found = client.get("/ipdr/counterparts", params={"case_id": case.id}).json()
    assert [(m["number"], m["other"]) for m in found["matched"]] == [(A, B)]
    assert [(r["ip"], r["port"], r["numbers"]) for r in found["requests"]] == [("106.219.10.21", 45001, [C])]
