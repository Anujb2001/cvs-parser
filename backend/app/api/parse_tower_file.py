"""Parser for operator cell-tower master files (CGI -> latitude/longitude).

Operators send one file per state (circle) every month, in the DoT layout:

    CGI | Service provider | Zone/Circle | Town | Site Name | Site Address |
    Land Mark | Latitude | Longitude | Azimuth angle | Status | Status Change Date

Real exports are damaged in two recurring ways, both recovered here:

* Split records: a tab, quote or line break inside the address pushes the
  rest of the record (latitude, longitude, azimuth, status, date) into the
  following spreadsheet row(s).
* Caret records: a whole record lands in the CGI cell joined by "^"
  ("4058720303330^RJIL^Delhi^..."), with the remaining fields in the
  following cells.

A record starts at a row whose first cell begins with a CGI. Rows that don't
are continuation rows of the record above. When the coordinates are not in
their columns, they are taken from the first (latitude, longitude) pair of
numbers found in the record's cells.

Airtel's own files have another layout: the CGI is the second or third column,
there is no provider column (the operator follows from the MCC-MNC in the
CGI), and every row is complete. The column with the CGIs is found from the
data below the header, see _cgi_column().
"""

from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

from app.core.plmn import operator_of_cgi

# Coordinates must fall inside India's bounding box. Also used to repair values
# that lost their decimal point in the export (2859599663 -> 28.59599663).
LAT_MIN, LAT_MAX = 6.0, 38.0
LON_MIN, LON_MAX = 68.0, 98.0

# A CGI as operators write it: Indian MCC (404/405/406) followed by hex digits
# (Jio "4058720281130", VI "404012100510121"), or dash-separated
# MCC-MNC-LAC-CI (Airtel "404-10-202-44878"). Requiring the MCC keeps phone
# numbers, which start continuation rows of damaged records, from passing as CGIs.
CGI_RE = re.compile(r"^40[456][0-9A-Fa-f]{9,17}$|^40[456]-\d{2,3}-[0-9A-Fa-f]+-[0-9A-Fa-f]+$")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})")
STATUS_WORDS = ("IN SERVICE", "COMMISSIONED", "DE-COMMISSIONED", "DECOMMISSIONED", "INACTIVE", "ACTIVE")

# Header keyword -> field. Checked in order; the first column that matches wins.
HEADER_FIELDS = [
    ("cgi", ("cgi", "cell id", "cellid", "cell_id")),
    ("provider", ("service provider", "provider", "operator", "tsp")),
    ("circle", ("circle", "zone", "lsa")),
    ("town", ("town", "city", "district")),
    ("site_name", ("site name",)),
    ("site_address", ("address",)),
    ("landmark", ("land mark", "landmark")),
    ("latitude", ("latitude", "lat")),
    ("longitude", ("longitude", "long")),
    ("azimuth", ("azimuth",)),
    ("status_date", ("status change date", "date")),
    ("status", ("status",)),
]

PROVIDER_ALIASES = [
    ("JIO", ("RJIL", "JIO", "RELIANCE")),
    ("AIRTEL", ("AIRTEL", "BHARTI")),
    ("VI", ("VODAFONE", "IDEA", "VIL", "VI")),
    ("BSNL", ("BSNL",)),
    ("MTNL", ("MTNL",)),
]


@dataclass
class TowerParseResult:
    towers: List[dict]
    sheet: str = ""
    rows_read: int = 0
    records_found: int = 0
    recovered: int = 0  # damaged records whose coordinates were recovered
    duplicates: int = 0
    rejected: Dict[str, int] = field(default_factory=dict)
    rejected_examples: List[str] = field(default_factory=list)


def _clean(value) -> str:
    if value is None:
        return ""
    return str(value).replace("\t", " ").replace('"', "").replace("\\", "").strip()


def _first_cell(row: List[str]) -> str:
    return (row[0] if row else "").split("^", 1)[0].strip().strip('"').strip()


def _is_record_start(row: List[str]) -> bool:
    return bool(CGI_RE.match(_first_cell(row)))


def _cgi_column(data: List[List[str]], columns: Dict[str, int]) -> int:
    """Column holding the CGIs: the first one when its cells look like CGIs
    (DoT layout), else the one the header names."""
    sample = [row for row in data[:2000] if any(_clean(c) for c in row)][:200]
    if not sample or any(_is_record_start(row) for row in sample):
        return 0
    return columns["cgi"]


def _to_float(text: str) -> Optional[float]:
    try:
        return float(_clean(text))
    except ValueError:
        return None


def _fit(value: Optional[float], lo: float, hi: float) -> Optional[float]:
    """Return value if it lies in [lo, hi], repairing a lost decimal point."""
    if value is None or value <= 0:
        return None
    if hi < value < 1000:
        return None  # out of range, but not a lost decimal point (e.g. a swapped value)
    while value > hi:
        value /= 10
    return value if lo <= value <= hi else None


def normalize_cgi(cgi: str) -> str:
    """Matching key shared with CDR/IPDR/GPRS cell IDs: trimmed, lower case."""
    return cgi.strip().strip("'").lower()


def normalize_provider(text: str) -> str:
    upper = _clean(text).upper()
    for name, aliases in PROVIDER_ALIASES:
        if any(re.search(rf"\b{alias}\b", upper) for alias in aliases):
            return name
    return upper[:32] or "UNKNOWN"


def _read_rows(path: str) -> tuple[str, List[List[str]]]:
    """All rows of the best sheet (or the CSV) as lists of strings."""
    if path.lower().endswith((".xlsx", ".xls", ".xlsm", ".xlsb", ".ods")):
        import fastexcel

        reader = fastexcel.read_excel(path)
        best_name, best_rows = "", []
        for name in reader.sheet_names:
            df = reader.load_sheet(name, header_row=None, dtypes="string").to_polars()
            if df.height > len(best_rows):
                best_name = name
                best_rows = [[v if v is not None else "" for v in row] for row in df.iter_rows()]
        return best_name, best_rows

    with open(path, "r", encoding="utf-8", errors="ignore", newline="") as f:
        text = f.read()
    sample = text[:20000]
    delimiter = max([",", "\t", ";", "|"], key=sample.count)
    return "", [list(row) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _find_header(rows: List[List[str]]) -> tuple[int, Dict[str, int]]:
    for idx, row in enumerate(rows[:30]):
        names = [_clean(c).lower() for c in row]
        columns: Dict[str, int] = {}
        for fld, keywords in HEADER_FIELDS:
            # Best keyword first: "Circle name" is the circle, not "Zone Name"
            for keyword in keywords:
                for i, name in enumerate(names):
                    if i in columns.values() or keyword not in name:
                        continue
                    if fld == "status" and "date" in name:
                        continue
                    if fld == "status_date" and "on air" in name:
                        continue  # when the site was built, not a status change
                    if fld == "latitude" and "long" in name and "lat" in name:
                        continue  # combined "Lat/Long" column: not a latitude column
                    columns[fld] = i
                    break
                if fld in columns:
                    break
        if {"cgi", "latitude", "longitude"} <= columns.keys():
            return idx, columns
    raise ValueError(
        "Could not find the header row: expected columns for CGI / Cell ID, Latitude and Longitude."
    )


def _field(row: List[str], columns: Dict[str, int], name: str) -> str:
    i = columns.get(name)
    return _clean(row[i]) if i is not None and i < len(row) else ""


def _recover_from_tokens(tokens: List[str]) -> Optional[dict]:
    """Find latitude, longitude, azimuth, status and date in a damaged record."""
    for i in range(1, len(tokens) - 1):
        lat = _fit(_to_float(tokens[i]), LAT_MIN, LAT_MAX)
        lon = _fit(_to_float(tokens[i + 1]), LON_MIN, LON_MAX) if lat else None
        if lat and lon:
            rest = tokens[i + 2 :]
            found = {"latitude": lat, "longitude": lon, "azimuth": "", "status": "", "status_date": ""}
            if rest and _to_float(rest[0]) is not None:
                found["azimuth"] = rest[0]
            for t in rest:
                upper = t.upper()
                if not found["status"] and any(w in upper for w in STATUS_WORDS):
                    found["status"] = upper
                m = DATE_RE.search(t)
                if m and not found["status_date"]:
                    found["status_date"] = m.group(1)
            return found
    return None


def _has_status(text: str) -> bool:
    return any(w in (text or "").upper() for w in STATUS_WORDS)


def _parse_date(text: str) -> Optional[datetime]:
    m = DATE_RE.search(text or "")
    if not m:
        return None
    try:
        return datetime.fromisoformat(m.group(1).replace("T", " "))
    except ValueError:
        return None


def _parse_azimuth(text: str) -> Optional[int]:
    value = _to_float(text)
    if value is None or not 0 <= value <= 360:
        return None
    return int(round(value))


def parse_tower_file(path: str, source_file: Optional[str] = None) -> TowerParseResult:
    sheet, rows = _read_rows(path)
    header_idx, columns = _find_header(rows)
    data = rows[header_idx + 1 :]
    result = TowerParseResult(towers=[], sheet=sheet, rows_read=len(data))
    source_file = source_file or os.path.basename(path)

    def reject(reason: str, example: str) -> None:
        result.rejected[reason] = result.rejected.get(reason, 0) + 1
        if len(result.rejected_examples) < 5:
            result.rejected_examples.append(f"{reason}: {example[:120]}")

    cgi_column = _cgi_column(data, columns)
    if cgi_column:
        # Put the CGI first, as in the DoT layout, and move the others along
        # (in place: a state's file is large)
        for i, row in enumerate(data):
            if len(row) > cgi_column:
                row.insert(0, row.pop(cgi_column))
        columns = {
            f: 0 if i == cgi_column else i + 1 if i < cgi_column else i for f, i in columns.items()
        }

    # Group rows into records: a record starts at a row beginning with a CGI.
    records: List[List[List[str]]] = []
    for row in data:
        if not any(_clean(c) for c in row):
            continue
        # In the Airtel layout rows are never split: one without a CGI is rejected
        if _is_record_start(row) or not records or cgi_column:
            records.append([row])
        else:
            records[-1].append(row)

    by_cgi: Dict[str, dict] = {}
    for record in records:
        start = record[0]
        if not _is_record_start(start):
            reject("no CGI", " | ".join(_clean(c) for c in start if _clean(c)))
            continue
        result.records_found += 1

        caret = "^" in (start[0] or "")
        if caret:
            # Rebuild the row from the "^"-joined first cell plus the other cells
            row = [t for t in start[0].split("^")] + list(start[1:])
        else:
            row = start
        cgi = _first_cell(row)

        tower = {
            "cell_id": normalize_cgi(cgi),
            "operator": normalize_provider(_field(row, columns, "provider"))
            if "provider" in columns
            else operator_of_cgi(cgi) or "UNKNOWN",
            "circle": _field(row, columns, "circle")[:64],
            "town": _field(row, columns, "town"),
            "site_name": _field(row, columns, "site_name"),
            "site_address": _field(row, columns, "site_address"),
            "landmark": _field(row, columns, "landmark"),
            "status": _field(row, columns, "status").upper(),
            "status_changed_at": _parse_date(_field(row, columns, "status_date")),
            "azimuth": _parse_azimuth(_field(row, columns, "azimuth")),
            "source_file": source_file,
        }

        raw_lat = _to_float(_field(row, columns, "latitude"))
        raw_lon = _to_float(_field(row, columns, "longitude"))
        lat = _fit(raw_lat, LAT_MIN, LAT_MAX)
        lon = _fit(raw_lon, LON_MIN, LON_MAX)
        if lat is None or lon is None:
            # Latitude and longitude swapped in the file (India's ranges don't overlap)
            swapped_lat = _fit(raw_lon, LAT_MIN, LAT_MAX)
            swapped_lon = _fit(raw_lat, LON_MIN, LON_MAX)
            if swapped_lat is not None and swapped_lon is not None:
                lat, lon = swapped_lat, swapped_lon
                result.recovered += 1
        if lat is None or lon is None:
            # Damaged record: search every cell of the record for the coordinates
            tokens = []
            for r in [row] + record[1:]:
                for cell in r:
                    tokens.extend(_clean(t) for t in str(cell or "").split("^"))
            found = _recover_from_tokens([t for t in tokens if t])
            if found:
                lat, lon = found["latitude"], found["longitude"]
                if tower["azimuth"] is None:
                    tower["azimuth"] = _parse_azimuth(found["azimuth"])
                if not _has_status(tower["status"]):
                    tower["status"] = found["status"]
                tower["status_changed_at"] = tower["status_changed_at"] or _parse_date(
                    found["status_date"]
                )
                result.recovered += 1
        elif caret:
            result.recovered += 1

        if lat is None or lon is None:
            reject("no valid latitude/longitude", cgi)
            continue
        if not _has_status(tower["status"]):
            tower["status"] = ""

        tower["latitude"], tower["longitude"] = round(lat, 6), round(lon, 6)
        if tower["cell_id"] in by_cgi:
            result.duplicates += 1
        by_cgi[tower["cell_id"]] = tower  # a later row for the same CGI wins

    result.towers = list(by_cgi.values())
    return result
