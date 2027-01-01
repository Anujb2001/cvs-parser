"""Guess operator, record type and source of an operator file from its banner,
header and name, to catch a wrong choice before the file is imported.

Each answer is None when the file does not say; only a clear contradiction
with the officer's choice is worth asking about.
"""

import os
import re
from dataclasses import dataclass
from typing import Optional

from app.core.telecom_reader import EXCEL_EXTENSIONS

_HEAD_BYTES = 64 * 1024

# What the file was requested by -> source_type. Airtel: "IPDR OF CELL ID :",
# "Call Details of Mobile No"; Vi: "CELLID:-", "MSISDN : -", "DESTIP:-".
_SOURCE_PATTERNS = [
    ("APPDUMP", re.compile(r"\b(?:ipdr|gprs|details) of destination ip\d?\b|^[\s\"]*destip\s*:", re.M)),
    ("DUMP", re.compile(r"\b(?:ipdr|gprs|details) of cell id\b|^[\s\"]*cellid\s*:", re.M)),
    ("MOBILE", re.compile(r"\b(?:ipdr|gprs|details) of mobile no\b|^[\s\"]*msisdn\s*:\s*-", re.M)),
]
# Jio writes the requested value, without saying what it is
_JIO_INPUT = re.compile(r"input value[^\n]*?:[\s,\"']*([0-9a-f.:]+)")
# ... and its data files have no banner at all, only a telling name
_JIO_NAMES = [
    ("DUMP", re.compile(r"cell[ _]?id_ipdr", re.I)),
    ("MOBILE", re.compile(r"msisdn_ipdr", re.I)),
    ("APPDUMP", re.compile(r"ipdr_\d{1,3}_\d{1,3}_\d{1,3}_\d{1,3}_", re.I)),
]


@dataclass
class Detected:
    operator: Optional[str] = None
    file_type: Optional[str] = None
    source_type: Optional[str] = None

    def conflicts(self, operator: str, file_type: str, source_type: str) -> dict:
        """What the file says where it differs from the officer's choice."""
        chosen = {"operator": operator, "file_type": file_type, "source_type": source_type}
        return {k: v for k, v in vars(self).items() if v and v != chosen[k]}


def _head(path: str) -> str:
    if path.lower().endswith(EXCEL_EXTENSIONS):
        import fastexcel

        df = (
            fastexcel.read_excel(path)
            .load_sheet(0, header_row=None, n_rows=40, dtypes="string")
            .to_polars()
        )
        return "\n".join(",".join(v or "" for v in row) for row in df.iter_rows()).lower()
    with open(path, "rb") as f:
        return f.read(_HEAD_BYTES).decode("utf-8", errors="ignore").lower()


def _operator(head: str) -> Optional[str]:
    if "bharti airtel" in head or "msisdn_userid" in head:
        return "AIRTEL"
    if "vodafone idea" in head or "vil call data" in head or "cgi-ld" in head:
        return "VI"
    if "leased circuit id for internet access" in head or "calling party telephone number" in head:
        return "JIO"
    return None


def _file_type(head: str) -> Optional[str]:
    if "called party telephone number" in head or "b party n" in head:
        return "CDR"
    if re.search(r"\bipdr of\b", head) or "destination_ip4" in head or "cgi-ld" in head:
        return "IPDR"
    if re.search(r"\bgprs of\b|gprs report", head):
        return "GPRS"
    return None  # Jio's IPDR and GPRS files share one layout


def _source_type(head: str, filename: str) -> Optional[str]:
    for source, pattern in _SOURCE_PATTERNS:
        if pattern.search(head):
            return source
    value = _JIO_INPUT.search(head)
    if value:
        text = value[1]
        if re.fullmatch(r"40[456][0-9a-f]{8,14}", text) and not re.fullmatch(r"91\d{10}", text):
            # 15 digits can also be an IMSI: only hex letters or 13 digits are surely a cell
            if re.search(r"[a-f]", text) or len(text) in (13, 14):
                return "DUMP"
        if re.fullmatch(r"(?:91|0)?[6-9]\d{9}", text):
            return "MOBILE"
    for source, pattern in _JIO_NAMES:
        if pattern.search(os.path.basename(filename)):
            return source
    return None


def detect(path: str, filename: str) -> Detected:
    """Never raises: an unreadable file is reported by the import itself."""
    try:
        head = _head(path)
    except Exception:
        return Detected()
    return Detected(_operator(head), _file_type(head), _source_type(head, filename))
