"""One rule for phone numbers and IMEIs, in Python and in ClickHouse SQL.

Operators write the same number as 9876543210, 919876543210 or 09876543210,
and the same IMEI with 14, 15 or 16 digits. Searches and groupings use the
clean form; the stored value is never changed.
"""

import re

# Service numbers: short codes (5-digit and similar), toll-free numbers and
# SMS sender names such as "AD-AIRBIL-S". Hidden by default, never deleted.
TOLL_FREE = ("1800", "1860")


# +91 / 0091 / 91 / 0 before a 10-digit mobile number. Only these are removed:
# machine SIMs have 13 digits (5751234567890) and foreign numbers other
# lengths, and their last 10 digits would be somebody else's number.
_PREFIX = r"^(?:0{0,2}91|0)([6-9][0-9]{9})$"
# Jio lists home broadband users by the router's address, e.g. 0011.2233.4455
_MAC = r"^[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}$|^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$"


def normalize_number(raw: str) -> str:
    """Clean form of a number typed by the officer, or '' if too short."""
    digits = re.sub(r"\D", "", raw or "")
    digits = re.sub(_PREFIX, r"\1", digits)
    return digits if len(digits) >= 10 else ""


def _sql(pattern: str) -> str:
    return "'" + pattern.replace("\\", "\\\\") + "'"


def _digits(column: str) -> str:
    return f"replaceRegexpAll({column}, '[^0-9]', '')"


def _plain_sql(column: str) -> str:
    """SQL: already a clean 10-digit mobile number. Nearly all values are, so
    this is tested before the much slower regexes."""
    return f"(length({column}) = 10 AND toUInt64OrZero({column}) >= 6000000000)"


def number_sql(column: str) -> str:
    """SQL: normalize_number() of a column. Values with letters (SMS sender
    names, router addresses) are kept as they are."""
    return (
        f"if({_plain_sql(column)} OR match({column}, '[A-Za-z]'), {column}, "
        f"replaceRegexpOne({_digits(column)}, {_sql(_PREFIX)}, '\\\\1'))"
    )


def is_service_sql(column: str) -> str:
    """SQL condition: the value is not a subscriber (short code, toll-free
    number, SMS sender name, or empty)."""
    digits = _digits(column)
    toll_free = " OR ".join(f"startsWith({digits}, '{p}')" for p in TOLL_FREE)
    return (
        f"(NOT {_plain_sql(column)} AND NOT match({column}, {_sql(_MAC)}) "
        f"AND (length({digits}) < 7 OR match({column}, '[A-Za-z]') "
        f"OR (length({digits}) BETWEEN 10 AND 12 AND ({toll_free}))))"
    )


def normalize_imei(raw: str) -> str:
    """First 14 digits (the phone itself), or '' when not an IMEI. Digit 15 is
    a check digit and 15-16 can be the software version: both vary between
    files for the same phone."""
    text = (raw or "").strip().strip("'")
    if not re.fullmatch(r"\d{14,16}", text):
        return ""
    imei = text[:14]
    return "" if len(set(imei)) == 1 or imei.startswith("00000000") else imei


def imei14_sql(column: str) -> str:
    """SQL: normalize_imei() of a column."""
    return (
        f"if(match({column}, '^[0-9]{{14,16}}$') "
        f"AND NOT startsWith({column}, '00000000') "
        f"AND length(replaceAll(left({column}, 14), left({column}, 1), '')) > 0, "
        f"left({column}, 14), '')"
    )
