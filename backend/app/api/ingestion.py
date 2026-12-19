import io
import ipaddress
import os
import tempfile
import uuid
from datetime import datetime
from typing import List, Optional

from app.api.parse_input_file import (
    parse_cdr_to_dataset,
    parse_gprs_to_dataset,
    parse_ipdr_to_dataset,
)
from app.core.database import get_clickhouse_client
from app.core.tower_locations import fill_locations
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
import numpy as np
import pandas as pd
import polars as pl

router = APIRouter()


def sanitize_ipv4(ip_str: str):
    """Ensures IP address string is a valid IPv4 address, returning None if invalid or missing."""
    if not ip_str or pd.isna(ip_str):
        return None
    ip_clean = str(ip_str).strip()
    if not ip_clean or ip_clean.lower() in ["none", "nan", "null", "0.0.0.0"]:
        return None
    try:
        ip_obj = ipaddress.ip_address(ip_clean)
        if ip_obj.version == 4:
            return ip_clean
    except ValueError:
        pass
    return None


def sanitize_ipv6(ip_str: str):
    """Ensures IP address string is a valid IPv6 address, returning None if invalid or missing."""
    if not ip_str or pd.isna(ip_str):
        return None
    ip_clean = str(ip_str).strip()
    if not ip_clean or ip_clean.lower() in ["none", "nan", "null"]:
        return None
    try:
        ip_obj = ipaddress.ip_address(ip_clean)
        if ip_obj.version == 6:
            return str(ip_obj)
    except ValueError:
        pass
    return None


CALL_TYPE_CODES = {
    "VOICE_IN": 1,
    "VOICE_OUT": 2,
    "SMS_IN": 3,
    "SMS_OUT": 4,
    "DATA": 5,
    "ROAMING": 6,
}


def map_call_type_enum(val) -> int:
    """Maps call type strings to ClickHouse Enum8 numbers."""
    if pd.isna(val) or not str(val).strip():
        return 1
    val_upper = str(val).upper().strip()
    if val_upper in CALL_TYPE_CODES:
        return CALL_TYPE_CODES[val_upper]

    # 1: Incoming Voice, 2: Outgoing Voice, 3: Incoming SMS, 4: Outgoing SMS, 5: Data, 6: Roaming
    if any(k in val_upper for k in ["SMS_IN", "SMSIN", "INCOMING SMS", "SMT"]):
        return 3
    elif any(
        k in val_upper for k in ["SMS_OUT", "SMSOUT", "OUTGOING SMS", "SMO"]
    ):
        return 4
    elif any(k in val_upper for k in ["IN", "VOICE_IN", "INCOMING", "MTC"]):
        return 1
    elif any(k in val_upper for k in ["OUT", "VOICE_OUT", "OUTGOING", "MOC"]):
        return 2
    elif any(k in val_upper for k in ["DATA", "GPRS", "INTERNET", "IP"]):
        return 5
    elif "ROAM" in val_upper:
        return 6
    return 1


SUPPORTED_FILE_TYPES = ["CDR", "IPDR", "GPRS"]

# Placeholder for non-Nullable IPv4 columns when a record has no IPv4 address
NO_IPV4 = "0.0.0.0"

# Where the records came from. Both kinds go into the same tables:
#   MOBILE: data requested for one suspect number (MSISDN)
#   DUMP:   tower dump, i.e. every number seen on a cell ID in a time window
SUPPORTED_SOURCE_TYPES = ["MOBILE", "DUMP"]


@router.post("/upload")
async def upload_telecom_dump(
    case_id: str = Form(...),
    file_type: str = Form(...),  # Expected: 'CDR', 'IPDR', 'GPRS'
    operator: str = Form("UNKNOWN"),
    source_type: str = Form("MOBILE"),  # 'MOBILE' (suspect number) or 'DUMP'

    files: Optional[List[UploadFile]] = File(None),
    file: Optional[UploadFile] = File(None),  # legacy single-file field
):
    """Ingest one or more files of the same type/operator into ClickHouse.

    Each file is parsed and inserted independently, so a bad file does not
    block the others. Per-file results are returned in ``files``.
    """
    ft_upper = file_type.upper().strip()
    if ft_upper not in SUPPORTED_FILE_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Invalid file_type provided. Supported types: 'CDR', 'IPDR', 'GPRS'.",
        )

    st_upper = source_type.upper().strip()
    if st_upper not in SUPPORTED_SOURCE_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Invalid source_type provided. Supported types: 'MOBILE', 'DUMP'.",
        )
    operator = operator.upper().strip() or "UNKNOWN"

    uploads = list(files or [])
    if file is not None:
        uploads.append(file)
    if not uploads:
        raise HTTPException(status_code=400, detail="No files uploaded.")

    results = []
    for upload in uploads:
        filename = upload.filename or "unnamed"
        try:
            contents = await upload.read()
            counts, located = _ingest_file(
                case_id, ft_upper, st_upper, operator, filename, contents
            )
            results.append(
                {
                    "filename": filename,
                    "status": "SUCCESS",
                    # rows_in_file = rows_ingested (new) + duplicates_ignored
                    **counts,
                    # rows of the file with latitude/longitude:
                    # from_file / from_tower_db / missing
                    "located": located,
                }
            )
        except HTTPException as e:
            results.append(
                {"filename": filename, "status": "FAILED", "error": e.detail}
            )
        finally:
            await upload.close()

    succeeded = [r for r in results if r["status"] == "SUCCESS"]
    if not succeeded:
        detail = "; ".join(f"{r['filename']}: {r['error']}" for r in results)
        raise HTTPException(status_code=400, detail=detail)

    total_rows = sum(r["rows_ingested"] for r in succeeded)
    total_duplicates = sum(r["duplicates_ignored"] for r in succeeded)
    return {
        "status": "SUCCESS" if len(succeeded) == len(results) else "PARTIAL",
        "case_id": case_id,
        "file_type": ft_upper,
        "source_type": st_upper,
        # Kept for single-file clients: first filename / total rows.
        "filename": results[0]["filename"],
        "rows_ingested": total_rows,
        "duplicates_ignored": total_duplicates,
        "files": results,
    }


def _ingest_file(
    case_id: str,
    ft_upper: str,
    source_type: str,
    operator: str,
    filename: str,
    contents: bytes,
) -> tuple:
    """Parse one file and insert its new records into ClickHouse.

    Returns ({rows_in_file, rows_ingested, duplicates_ignored}, location
    counts from fill_locations)."""
    if not contents:
        raise HTTPException(
            status_code=400, detail="Uploaded file is empty."
        )

    # Save uploaded file temporarily so parse functions can read from path
    file_ext = os.path.splitext(filename)[1]
    with tempfile.NamedTemporaryFile(delete=False, suffix=file_ext) as tmp_file:
        tmp_file.write(contents)
        tmp_path = tmp_file.name

    # 1. Parse raw dataset using parse_input_file parser
    try:
        if ft_upper == "CDR":
            df = parse_cdr_to_dataset(tmp_path)
        elif ft_upper == "IPDR":
            df = parse_ipdr_to_dataset(tmp_path)
        elif ft_upper == "GPRS":
            df = parse_gprs_to_dataset(tmp_path)
    except Exception as e:
        raise HTTPException(
            status_code=400, detail=f"Failed to parse file: {str(e)}"
        )
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    if df is None or df.empty or len(df.dropna(how="all")) == 0:
        raise HTTPException(
            status_code=400, detail="No valid data rows found in file."
        )

    pl_df = pl.from_pandas(df)

    # 2. Clean values (Strip whitespace & trailing/leading quotes)
    clean_exprs = []
    for col in pl_df.columns:
        clean_exprs.append(
            pl.col(col)
            .cast(pl.Utf8)
            .str.replace_all(r"^['\s]+|['\s]+$", "")
            .alias(col)
        )
    pl_df = pl_df.with_columns(clean_exprs)

    # Append Metadata
    pl_df = pl_df.with_columns(
        [
            pl.lit(case_id).alias("case_id"),
            pl.lit(filename).alias("file_id"),
            pl.lit(source_type).alias("source_type"),
            # The provider chosen at upload. Operator files have no provider
            # column: what the parsers find under "operator" is circle text
            # such as "HARYANA" or "ROAM".
            pl.lit(operator).alias("operator"),
        ]
    )

    # 3. Target Table Selection and Schema Normalization
    if ft_upper == "CDR":
        target_table = "forensic_logs.cdr_records"
        valid_columns = [
            "case_id",
            "caller_id",
            "receiver_id",
            "call_timestamp",
            "duration",
            "call_type",
            "imei",
            "imsi",
            "cell_id",
            "first_cgi",
            "last_cgi",
            "operator",
            "source_type",
            "circle",
            "file_id",
            "latitude",
            "longitude",
            "location_source",
        ]

    elif ft_upper == "IPDR":
        target_table = "forensic_logs.ipdr_records"
        valid_columns = [
            "case_id",
            "msisdn",
            "private_ip",
            "public_ip",
            "public_ip_v6",
            "public_port",
            "dest_ip",
            "dest_ip_v6",
            "dest_port",
            "session_start",
            "session_end",
            "upload_bytes",
            "download_bytes",
            "imei",
            "imsi",
            "cell_id",
            "operator",
            "source_type",
            "file_id",
            "latitude",
            "longitude",
            "location_source",
        ]

    elif ft_upper == "GPRS":
        target_table = "forensic_logs.gprs_records"
        valid_columns = [
            "case_id",
            "msisdn",
            "ipv4",
            "ipv6",
            "translated_ip",
            "translated_port",
            "destination_ip",
            "destination_port",
            "session_start",
            "session_end",
            "download_bytes",
            "upload_bytes",
            "total_bytes",
            "imei",
            "imsi",
            "cgi",
            "roaming_circle",
            "operator",
            "source_type",
            "network_type",
            "file_id",
            "latitude",
            "longitude",
            "location_source",
        ]

    # Populating missing fields with default fallbacks
    existing_cols = pl_df.columns
    for col in valid_columns:
        if col not in existing_cols:
            pl_df = pl_df.with_columns(pl.lit(None).alias(col))

    # Keep target columns in exact expected order
    pl_df = pl_df.select(valid_columns)

    # 4. Convert String Datetime column into native Datetime Datatype
    dt_target_col = "call_timestamp" if ft_upper == "CDR" else "session_start"

    pl_df = pl_df.with_columns(
        pl.col(dt_target_col)
        # Parsers already return datetimes; the string cast above renders
        # them as "2026-07-07 13:00:51.000000", so try that format first.
        .str.to_datetime(format="%Y-%m-%d %H:%M:%S%.f", strict=False)
        .fill_null(
            pl.col(dt_target_col).str.to_datetime(
                format="%d-%m-%Y %H:%M:%S", strict=False
            )
        )
        .fill_null(
            pl.col(dt_target_col).str.to_datetime(
                format="%d/%m/%Y %H:%M:%S", strict=False
            )
        )
        .fill_null(
            pl.col(dt_target_col).str.to_datetime(
                format="%Y-%m-%d %H:%M:%S", strict=False
            )
        )
        .fill_null(
            pl.col(dt_target_col).str.to_datetime(
                format="%d-%b-%Y %H:%M:%S", strict=False
            )
        )
        .fill_null(
            pl.col(dt_target_col).str.to_datetime(
                format="%d-%m-%y %H:%M", strict=False
            )
        )
        .fill_null(datetime.now())
        .alias(dt_target_col)
    )

    if ft_upper in ["IPDR", "GPRS"] and "session_end" in pl_df.columns:
        pl_df = pl_df.with_columns(
            pl.col("session_end")
            # Parsers already return datetimes; the string cast above renders
            # them as "2026-07-07 13:00:51.000000", so try that format first.
            .str.to_datetime(format="%Y-%m-%d %H:%M:%S%.f", strict=False)
            .fill_null(
                pl.col("session_end").str.to_datetime(
                    format="%d-%m-%Y %H:%M:%S", strict=False
                )
            )
            .fill_null(
                pl.col("session_end").str.to_datetime(
                    format="%d/%m/%Y %H:%M:%S", strict=False
                )
            )
            .fill_null(
                pl.col("session_end").str.to_datetime(
                    format="%Y-%m-%d %H:%M:%S", strict=False
                )
            )
            .fill_null(
                pl.col("session_end").str.to_datetime(
                    format="%d-%b-%Y %H:%M:%S", strict=False
                )
            )
            .fill_null(
                pl.col("session_end").str.to_datetime(
                    format="%d-%m-%y %H:%M", strict=False
                )
            )
            .fill_null(pl.col(dt_target_col))
            .alias("session_end")
        )

    # Operator timestamps are IST wall-clock times. Mark them as such: the
    # ClickHouse driver reads naive datetimes as UTC, which would shift every
    # record by +5:30 in the DateTime('Asia/Kolkata') columns.
    pl_df = pl_df.with_columns(
        [
            pl.col(c).dt.replace_time_zone("Asia/Kolkata")
            for c in (dt_target_col, "session_end")
            if c in pl_df.columns and pl_df.schema[c] == pl.Datetime
        ]
    )

    # Convert to Pandas DataFrame for strict type coercions
    pandas_df = pl_df.to_pandas()

    # 5. Explicit Type Castings
    if "duration" in pandas_df.columns:
        pandas_df["duration"] = (
            pd.to_numeric(pandas_df["duration"], errors="coerce")
            .fillna(0)
            .astype("uint32")
        )

    if ft_upper == "CDR":
        pandas_df["call_type"] = (
            pandas_df["call_type"].apply(map_call_type_enum).astype("int8")
        )
        pandas_df["circle"] = pandas_df["circle"].fillna("").astype(str)

    elif ft_upper == "IPDR":
        # public_ip / dest_ip are non-Nullable IPv4 in the sorting key, so
        # "no IPv4" (missing, or an IPv6-only session) is stored as 0.0.0.0.
        pandas_df["public_ip"] = (
            pandas_df["public_ip"].apply(sanitize_ipv4).fillna(NO_IPV4)
        )
        pandas_df["dest_ip"] = (
            pandas_df["dest_ip"].apply(sanitize_ipv4).fillna(NO_IPV4)
        )
        pandas_df["public_ip_v6"] = pandas_df["public_ip_v6"].apply(
            sanitize_ipv6
        )
        pandas_df["dest_ip_v6"] = pandas_df["dest_ip_v6"].apply(sanitize_ipv6)

        pandas_df["public_port"] = (
            pd.to_numeric(pandas_df["public_port"], errors="coerce")
            .fillna(0)
            .astype("uint16")
        )
        pandas_df["dest_port"] = (
            pd.to_numeric(pandas_df["dest_port"], errors="coerce")
            .fillna(0)
            .astype("uint16")
        )
        pandas_df["upload_bytes"] = (
            pd.to_numeric(pandas_df["upload_bytes"], errors="coerce")
            .fillna(0)
            .astype("uint64")
        )
        pandas_df["download_bytes"] = (
            pd.to_numeric(pandas_df["download_bytes"], errors="coerce")
            .fillna(0)
            .astype("uint64")
        )

    elif ft_upper == "GPRS":
        pandas_df["ipv4"] = pandas_df["ipv4"].apply(sanitize_ipv4)
        pandas_df["translated_ip"] = pandas_df["translated_ip"].apply(
            sanitize_ipv4
        )
        pandas_df["destination_ip"] = pandas_df["destination_ip"].apply(
            sanitize_ipv4
        )
        pandas_df["ipv6"] = pandas_df["ipv6"].apply(sanitize_ipv6)

        pandas_df["translated_port"] = (
            pd.to_numeric(pandas_df["translated_port"], errors="coerce")
            .fillna(0)
            .astype("uint16")
        )
        pandas_df["destination_port"] = (
            pd.to_numeric(pandas_df["destination_port"], errors="coerce")
            .fillna(0)
            .astype("uint16")
        )

        pandas_df["download_bytes"] = (
            pd.to_numeric(pandas_df["download_bytes"], errors="coerce")
            .fillna(0)
            .astype("uint64")
        )
        pandas_df["upload_bytes"] = (
            pd.to_numeric(pandas_df["upload_bytes"], errors="coerce")
            .fillna(0)
            .astype("uint64")
        )
        pandas_df["total_bytes"] = (
            pd.to_numeric(pandas_df["total_bytes"], errors="coerce")
            .fillna(0)
            .astype("uint64")
        )

    # EXCLUDE all IPv4 / IPv6 / Datetime columns from string conversion
    # so ClickHouse driver correctly passes NULLs instead of ""
    excluded_cols = [
        dt_target_col,
        "session_end",
        "ipv4",
        "ipv6",
        "translated_ip",
        "destination_ip",
        "public_ip",
        "public_ip_v6",
        "dest_ip",
        "dest_ip_v6",
        "latitude",
        "longitude",
    ]

    for col in pandas_df.columns:
        if (
            col not in excluded_cols
            and not pd.api.types.is_numeric_dtype(pandas_df[col])
        ):
            pandas_df[col] = pandas_df[col].fillna("").astype(str)

    if len(pandas_df) == 0:
        raise HTTPException(
            status_code=400,
            detail="No valid data records remaining after parsing.",
        )

    # 6. ClickHouse Batch Ingestion
    ch_client = get_clickhouse_client()

    # Cell location: keep the file's coordinates, look up the rest by cell ID
    cell_col = "cgi" if ft_upper == "GPRS" else "cell_id"
    located = fill_locations(ch_client, pandas_df, cell_col)

    try:
        counts = _insert_new_records(ch_client, target_table, pandas_df, case_id)
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"ClickHouse batch insert failed: {str(e)}"
        )

    return counts, located


def _insert_new_records(client, target_table: str, df: pd.DataFrame, case_id: str) -> dict:
    """Insert only records not already stored for this case.

    Rows go into a temporary in-memory table with the target's structure, so
    ClickHouse computes record_hash for them exactly as for stored rows (see
    RECORD_KEY_COLUMNS in app/core/schema.py). Rows whose hash already exists
    in the case are skipped. Identical rows within one file are all kept: the
    operator sent them, and they cannot be told apart.
    """
    staging = f"forensic_logs.staging_{uuid.uuid4().hex}"
    columns = ", ".join(df.columns)
    existing = (
        f"record_hash IN (SELECT record_hash FROM {target_table} "
        "WHERE case_id = {case_id:String})"
    )
    client.command(f"CREATE TABLE {staging} AS {target_table} ENGINE = Memory")
    try:
        client.insert_df(table=staging, df=df)
        duplicates = client.query(
            f"SELECT count() FROM {staging} WHERE {existing}",
            parameters={"case_id": case_id},
        ).result_rows[0][0]
        if duplicates < len(df):
            client.command(
                f"INSERT INTO {target_table} ({columns}) "
                f"SELECT {columns} FROM {staging} WHERE NOT {existing}",
                parameters={"case_id": case_id},
            )
    finally:
        client.command(f"DROP TABLE IF EXISTS {staging}")

    return {
        "rows_in_file": len(df),
        "rows_ingested": len(df) - int(duplicates),
        "duplicates_ignored": int(duplicates),
    }