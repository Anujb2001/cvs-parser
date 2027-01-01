"""Numbers, IMEIs, file detection, streaming reader and tower files.

All numbers, addresses and cells are made up. No database needed."""

import datetime

import pandas as pd
import pytest

from app.api.parse_input_file import iter_dataset
from app.api.parse_tower_file import parse_tower_file
from app.core.file_detect import detect
from app.core.importer import prepare_batch, sanitize_ipv6, valid_ipv4
from app.core.numbers import normalize_imei, normalize_number
from app.core.plmn import operator_of_cgi
from tests.test_ipdr_parser import AIRTEL, JIO, VI


@pytest.mark.parametrize(
    "raw, clean",
    [
        ("9876500001", "9876500001"),
        ("919876500001", "9876500001"),
        ("+91 98765 00001", "9876500001"),
        ("09876500001", "9876500001"),
        ("00919876500001", "9876500001"),
        ("5751234567890", "5751234567890"),  # machine SIM: never cut to 10 digits
        ("12345", ""),
        ("", ""),
    ],
)
def test_normalize_number(raw, clean):
    assert normalize_number(raw) == clean


def test_imei_ignores_the_last_digits():
    assert normalize_imei("35000000000060") == "35000000000060"
    assert normalize_imei("350000000000601") == normalize_imei("3500000000006099")
    for bad in ("", "0", "00000000000000", "111111111111111", "12345", "35000000000060x"):
        assert normalize_imei(bad) == ""


def test_operator_of_cgi():
    assert operator_of_cgi("404-10-2311-1001") == "AIRTEL"
    assert operator_of_cgi("404012100500001") == "VI"
    assert operator_of_cgi("4058580026c10") == "JIO"
    assert operator_of_cgi("310-10-1-1") == ""


def test_addresses():
    found = valid_ipv4(
        pd.Series(["1.2.3.4", " 10.0.0.1 ", "0.0.0.0", "256.1.1.1", "1.2.3", "01.2.3.4", "", None, "::1"])
    )
    assert list(found.where(found.notna(), None)) == ["1.2.3.4", "10.0.0.1"] + [None] * 7
    assert sanitize_ipv6("2402:3a80:0ea1:ab77:0000:0000:0348:7202") == "2402:3a80:ea1:ab77::348:7202"
    assert sanitize_ipv6("1.2.3.4") is None


@pytest.mark.parametrize("text, operator", [(AIRTEL, "AIRTEL"), (JIO, "JIO"), (VI, "VI")])
def test_detect_operator(tmp_path, text, operator):
    path = tmp_path / "file.csv"
    path.write_text(text)
    found = detect(str(path), "file.csv")
    assert found.operator == operator
    wrong = "VI" if operator != "VI" else "JIO"
    assert found.conflicts(wrong, "IPDR", "DUMP")["operator"] == operator
    assert "operator" not in found.conflicts(operator, "IPDR", "DUMP")


def test_detect_source(tmp_path):
    """A tower dump chosen as suspect mobile is noticed."""
    path = tmp_path / "f.csv"
    path.write_text(AIRTEL)
    assert detect(str(path), "f.csv").conflicts("AIRTEL", "IPDR", "MOBILE") == {"source_type": "DUMP"}


def test_detect_unknown_file(tmp_path):
    path = tmp_path / "x.csv"
    path.write_text("a,b\n1,2\n")
    assert detect(str(path), "x.csv").conflicts("JIO", "CDR", "MOBILE") == {}


@pytest.mark.parametrize("text", [AIRTEL, VI])
def test_batches_equal_whole_file_and_stop_at_footer(tmp_path, text):
    lines = text.splitlines()
    first = next(i for i, line in enumerate(lines) if line.split(",")[0].isdigit())
    lines[first + 1:first + 1] = [lines[first]] * 23
    path = tmp_path / "f.csv"
    path.write_text("\n".join(lines))
    whole = pd.concat(iter_dataset("IPDR", str(path)), ignore_index=True)
    parts = list(iter_dataset("IPDR", str(path), 10))
    assert len(whole) == 25  # without the disclaimer
    assert len(parts) == 3
    pd.testing.assert_frame_equal(whole, pd.concat(parts, ignore_index=True), check_dtype=False)


def test_times_are_indian(tmp_path):
    path = tmp_path / "f.csv"
    path.write_text(AIRTEL)
    rows = next(iter_dataset("IPDR", str(path)))
    meta = dict(case_id="T", file_id="f", operator="AIRTEL", source_type="DUMP", import_id="i")
    batch = prepare_batch(rows, "IPDR", meta, datetime.datetime(2026, 1, 1))
    assert str(batch["event_time"].iloc[0]) == "2026-06-01 00:06:06+05:30"


def test_airtel_tower_file(tmp_path):
    """Airtel's layout: the CGI is not the first column and no provider is given."""
    path = tmp_path / "towers.csv"
    path.write_text(
        "S No,Site Name,CGI,Site Address,Latitude,Longitude,Azimuth,Status\n"
        "1,Site A,404-10-100-1001,Sector 1 Delhi,28.6001,77.2001,120,COMMISSIONED\n"
        "2,Site B,404-10-100-1002,Sector 2 Delhi,28.6002,77.2002,240,COMMISSIONED\n"
        "3,Site C,404-10-100-1003,Sector 3 Delhi,0,0,0,COMMISSIONED\n"
    )
    result = parse_tower_file(str(path))
    towers = {t["cell_id"]: t for t in result.towers}
    assert set(towers) == {"404-10-100-1001", "404-10-100-1002"}
    assert towers["404-10-100-1001"]["operator"] == "AIRTEL"
    assert towers["404-10-100-1001"]["latitude"] == pytest.approx(28.6001)
    assert sum(result.rejected.values()) == 1  # no usable coordinates
