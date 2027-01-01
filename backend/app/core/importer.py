"""Import one operator file into ClickHouse, batch by batch.

    file -> batches of parsed rows -> staging table -> new records -> target table

Nothing reaches the target table until the whole file has been read, and
every record carries the import's id, so a failed or cancelled import leaves
nothing behind. Runs in the import worker (app/worker.py), not in the API.
"""

import ipaddress
import logging
from datetime import datetime
from typing import Callable, Dict, List, Optional

import pandas as pd

from app.api.parse_input_file import iter_dataset
from app.core.config import settings
from app.core.database import get_clickhouse_client
from app.core.schema import RECORD_KEY_COLUMNS
from app.core.tower_locations import fill_locations

logger = logging.getLogger(__name__)

DB = "forensic_logs"
NO_IPV4 = "0.0.0.0"
# The staging table is merged into the target in slices of this many rows at
# most, so the duplicate check of a huge file does not need much memory.
MERGE_SLICE_ROWS = 1_000_000

CALL_TYPE_CODES = {
    "VOICE_IN": 1, "VOICE_OUT": 2, "SMS_IN": 3, "SMS_OUT": 4, "DATA": 5, "ROAMING": 6,
}

# Table, time column, cell column and columns taken from the parser, per file type
TABLES = {
    "CDR": {
        "table": "cdr_records", "time": "call_timestamp", "cell": "cell_id",
        "text": ["caller_id", "receiver_id", "imei", "imsi", "cell_id", "first_cgi", "last_cgi", "circle"],
        "ipv4": [], "ipv4_required": [], "ipv6": [],
        "numbers": {"duration": "uint32"},
        "times": ["call_timestamp"],
    },
    "IPDR": {
        "table": "ipdr_records", "time": "session_start", "cell": "cell_id",
        "text": ["msisdn", "private_ip", "imei", "imsi", "cell_id", "last_cell_id", "network_type",
                 "roaming_circle", "apn", "pdp_ipv4", "pdp_ipv6"],
        # Non-Nullable IPv4 in the sorting key: "no IPv4" is stored as 0.0.0.0
        "ipv4": [], "ipv4_required": ["public_ip", "dest_ip"],
        "ipv6": ["public_ip_v6", "dest_ip_v6"],
        "numbers": {"public_port": "uint16", "dest_port": "uint16", "source_port": "uint16",
                    "upload_bytes": "uint64", "download_bytes": "uint64"},
        "times": ["session_start", "session_end", "event_time"],
    },
    "GPRS": {
        "table": "gprs_records", "time": "session_start", "cell": "cgi",
        "text": ["msisdn", "imei", "imsi", "cgi", "roaming_circle", "network_type"],
        "ipv4": ["ipv4", "translated_ip", "destination_ip"], "ipv4_required": [], "ipv6": ["ipv6"],
        "numbers": {"translated_port": "uint16", "destination_port": "uint16",
                    "upload_bytes": "uint64", "download_bytes": "uint64", "total_bytes": "uint64"},
        "times": ["session_start", "session_end"],
    },
}


class ImportCancelled(Exception):
    pass


_OCTET = r"(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])"
_IPV4 = rf"^(?:{_OCTET}\.){{3}}{_OCTET}$"


def valid_ipv4(series: pd.Series) -> pd.Series:
    """Valid IPv4 addresses other than 0.0.0.0; everything else becomes None.
    One pattern over the whole column: nearly every row has another address."""
    text = series.astype("string").fillna("").str.strip()
    valid = (text.str.match(_IPV4) & (text != NO_IPV4)).astype(bool)
    return text.astype(object).where(valid, None)


def sanitize_ipv6(value) -> Optional[str]:
    """The address in short form if it is a valid IPv6 address, else None."""
    text = str(value).strip()
    if ":" not in text:
        return None
    try:
        return str(ipaddress.IPv6Address(text))
    except ValueError:
        return None


def _map_unique(series: pd.Series, function: Callable) -> pd.Series:
    """Apply a slow per-value function once per different value."""
    known = {v: function(v) for v in series.dropna().unique()}
    return pd.Series([known.get(v) for v in series], index=series.index, dtype=object)


def _text(series: pd.Series) -> pd.Series:
    """Text without surrounding spaces and quotes; missing -> ''."""
    s = series.astype("string").str.strip("' \t\r\n").fillna("")
    return s.mask(s.isin(["nan", "None", "NaN", "<NA>"]), "").astype(object)


def prepare_batch(
    df: pd.DataFrame, file_type: str, meta: Dict[str, str], now: datetime
) -> pd.DataFrame:
    """Parsed rows -> rows with the target table's columns and types."""
    spec = TABLES[file_type]
    out = pd.DataFrame(index=df.index)
    for name, value in meta.items():
        out[name] = value
    for col in spec["text"]:
        out[col] = _text(df[col])
    if file_type == "IPDR":
        # Same text form as the IPv6 columns, e.g. Vi's expanded
        # "2402:3a80:0ea1:ab77:0000:0000:0348:7202" -> "2402:3a80:ea1:ab77::348:7202"
        out["pdp_ipv4"] = valid_ipv4(out["pdp_ipv4"]).fillna("")
        out["pdp_ipv6"] = _map_unique(out["pdp_ipv6"], sanitize_ipv6).fillna("")
    for col in spec["ipv4"]:
        out[col] = valid_ipv4(df[col])
    for col in spec["ipv4_required"]:
        out[col] = valid_ipv4(df[col]).fillna(NO_IPV4)
    for col in spec["ipv6"]:
        out[col] = _map_unique(df[col], sanitize_ipv6)
    for col, dtype in spec["numbers"].items():
        numbers = pd.to_numeric(df[col], errors="coerce").fillna(0)
        if dtype == "uint16":
            numbers = numbers.where(numbers.between(0, 65535), 0)
        out[col] = numbers.clip(lower=0).astype(dtype)
    if file_type == "CDR":
        out["call_type"] = df["call_type"].map(CALL_TYPE_CODES).fillna(1).astype("int8")

    # Operator times are Indian wall-clock times. Say so: the ClickHouse driver
    # reads plain datetimes as UTC and would shift every record by 5:30.
    main = pd.to_datetime(df[spec["time"]]).fillna(now)
    for col in spec["times"]:
        values = main if col == spec["time"] else pd.to_datetime(df[col]).fillna(main)
        out[col] = values.dt.tz_localize("Asia/Kolkata")

    out["latitude"], out["longitude"] = df["latitude"], df["longitude"]
    return out


class _Coverage:
    """Counts rows with a value, to warn when a whole column is empty."""

    CHECKS = {
        "CDR": {"a phone number": ["caller_id"], "an IMEI": ["imei"], "a cell ID": ["cell_id"]},
        "IPDR": {
            "a phone number": ["msisdn"],
            "a public IP address": ["public_ip", "public_ip_v6"],
            "a public port": ["public_port"],
            "a destination IP address": ["dest_ip", "dest_ip_v6"],
            "a cell ID": ["cell_id"],
        },
        "GPRS": {"a phone number": ["msisdn"], "a cell ID": ["cgi"]},
    }

    def __init__(self, file_type: str):
        self.checks = self.CHECKS[file_type]
        self.seen = dict.fromkeys(self.checks, 0)
        self.undated = 0

    def add(self, batch: pd.DataFrame, undated: int) -> None:
        self.undated += undated
        for label, columns in self.checks.items():
            filled = pd.Series(False, index=batch.index)
            for col in columns:
                filled |= batch[col].notna() & ~batch[col].isin(["", NO_IPV4, 0])
            self.seen[label] += int(filled.sum())

    def warnings(self) -> List[str]:
        found = [f"No row has {label}." for label, n in self.seen.items() if n == 0]
        if self.undated:
            found.append(
                f"{self.undated:,} row(s) have no readable date and were given the import time."
            )
        return found


def staging_table(import_id: str) -> str:
    return f"{DB}.staging_{import_id}"


def discard_import(client, import_id: str, case_id: str, file_type: str) -> None:
    """Remove everything an unfinished import wrote."""
    client.command(f"DROP TABLE IF EXISTS {staging_table(import_id)}")
    client.command(
        f"DELETE FROM {DB}.{TABLES[file_type]['table']} "
        "WHERE case_id = {case_id:String} AND import_id = {import_id:String}",
        parameters={"case_id": case_id, "import_id": import_id},
    )


def _merge(client, staging: str, target: str, time_col: str, columns: List[str], meta: dict, rows: int) -> dict:
    """Insert the staged records the case does not have yet, one copy of each."""
    low, high = client.query(
        f"SELECT toString(min({time_col})), toString(max({time_col})) FROM {staging}"
    ).result_rows[0]
    params = {"case_id": meta["case_id"], "import_id": meta["import_id"], "low": low, "high": high}
    slices = max(1, -(-rows // MERGE_SLICE_ROWS))
    step = 2**64 // slices
    names = ", ".join(columns)
    distinct = 0
    for i in range(slices):
        # Ranges of the fingerprint: equal records always fall into the same slice
        first, last = i * step, (2**64 - 1 if i == slices - 1 else (i + 1) * step - 1)
        in_slice = f"record_hash BETWEEN {first} AND {last}"
        distinct += client.query(
            f"SELECT uniqExact(record_hash) FROM {staging} WHERE {in_slice}"
        ).result_rows[0][0]
        client.command(
            f"""
            INSERT INTO {target} ({names})
            SELECT {names} FROM {staging}
            WHERE {in_slice} AND record_hash NOT IN (
                SELECT record_hash FROM {target}
                WHERE case_id = {{case_id:String}} AND import_id != {{import_id:String}}
                  AND {time_col} BETWEEN {{low:DateTime('Asia/Kolkata')}} AND {{high:DateTime('Asia/Kolkata')}}
                  AND {in_slice}
            )
            LIMIT 1 BY record_hash
            """,
            parameters=params,
        )
    added = client.query(
        f"SELECT count() FROM {target} WHERE case_id = {{case_id:String}} AND import_id = {{import_id:String}}",
        parameters=params,
    ).result_rows[0][0]
    return {
        "rows_in_file": rows,
        "rows_ingested": int(added),
        "duplicates_ignored": int(distinct - added),
        "repeats_in_file": int(rows - distinct),
    }


def import_file(
    path: str,
    filename: str,
    case_id: str,
    file_type: str,
    operator: str,
    source_type: str,
    import_id: str,
    progress: Callable[[str, int], None] = lambda state, rows: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> dict:
    """Import one file. Returns the counts, location sources and warnings.

    Raises ValueError with a message for the officer when the file cannot be
    read, ImportCancelled when cancelled() became true."""
    spec = TABLES[file_type]
    target = f"{DB}.{spec['table']}"
    staging = staging_table(import_id)
    meta = {
        "case_id": case_id, "file_id": filename, "operator": operator,
        "source_type": source_type, "import_id": import_id,
    }
    client = get_clickhouse_client()
    coverage = _Coverage(file_type)
    located = {"from_file": 0, "from_tower_db": 0, "missing": 0}
    now = datetime.now().replace(microsecond=0)
    rows = 0
    columns: List[str] = []
    try:
        # Sorted by fingerprint, so that _merge reads one slice at a time
        client.command(
            f"CREATE TABLE {staging} AS {target} ENGINE = MergeTree "
            "PARTITION BY tuple() PRIMARY KEY record_hash ORDER BY record_hash"
        )
        for parsed in iter_dataset(file_type, path, settings.IMPORT_BATCH_ROWS):
            if cancelled():
                raise ImportCancelled()
            batch = prepare_batch(parsed, file_type, meta, now)
            coverage.add(batch, int(pd.to_datetime(parsed[spec["time"]]).isna().sum()))
            for source, n in fill_locations(client, batch, spec["cell"]).items():
                located[source] += n
            client.insert_df(table=staging, df=batch)
            columns = list(batch.columns)
            rows += len(batch)
            progress("READING", rows)
        if cancelled():
            raise ImportCancelled()
        progress("SAVING", rows)
        counts = _merge(client, staging, target, spec["time"], columns, meta, rows)
    except BaseException:
        try:
            discard_import(client, import_id, case_id, file_type)
        except Exception:
            logger.exception("Could not clean up after import %s", import_id)
        raise
    client.command(f"DROP TABLE IF EXISTS {staging}")
    return {**counts, "located": located, "warnings": coverage.warnings()}


assert all(spec["table"] in RECORD_KEY_COLUMNS for spec in TABLES.values())
