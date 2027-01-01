"""Read operator files (CSV / TXT / Excel) as batches of rows.

Operator exports have a banner above the header and a disclaimer below the
data. The reader finds the header row, stops at the disclaimer and yields
pandas DataFrames of text, so that a 2 GB file never sits in memory.
Excel files are read whole (the format cannot be streamed), then cut up.
"""

import re
from dataclasses import dataclass
from typing import Iterator, List, Optional, Tuple

import pandas as pd

DELIMITERS = [",", "\t", ";", "|"]
EXCEL_EXTENSIONS = (".xls", ".xlsx")
_BLOCK = 4 * 1024 * 1024


@dataclass(frozen=True)
class Layout:
    """How to find the table of one file type."""

    header_keywords: Tuple[str, ...]
    # Lines starting with these are banner lines, never the header
    banner_prefixes: Tuple[str, ...]
    excel_banner_prefixes: Tuple[str, ...]
    min_keywords: int
    min_delimiters: int
    # The data ends at the first line containing one of these
    footer_keywords: Tuple[str, ...]


class _TableText:
    """File-like text of the table: the header line, then the data lines up to
    the footer, without "-----" separator lines."""

    def __init__(self, handle, header: str, footer: Tuple[str, ...]):
        self._handle = handle
        self._footer = footer
        self._buffer = header
        self._pos = 0
        self._done = False

    def _has_footer(self, text: str) -> bool:
        lower = text.lower()
        return any(k in lower for k in self._footer)

    def _fill(self) -> bool:
        if self._done:
            return False
        lines = self._handle.readlines(_BLOCK)
        if not lines:
            self._done = True
            return False
        text = "".join(lines)
        # Plain substring tests on lower-cased text: several times faster than
        # a case-insensitive regex over every line
        if self._has_footer(text):
            for i, line in enumerate(lines):
                if self._has_footer(line):
                    lines = lines[:i]
                    self._done = True
                    break
            text = "".join(lines)
        if "---" in text:
            text = "".join(ln for ln in lines if not ln.lstrip().startswith("---"))
        self._buffer = self._buffer[self._pos:] + text
        self._pos = 0
        return True

    def read(self, size: int = -1) -> str:
        while size < 0 or len(self._buffer) - self._pos < size:
            if not self._fill():
                break
        end = len(self._buffer) if size < 0 else self._pos + size
        out = self._buffer[self._pos:end]
        self._pos += len(out)
        return out

    def __iter__(self):
        return self

    def __next__(self) -> str:  # pandas only checks that the object is iterable
        raise StopIteration


def _find_text_header(path: str, layout: Layout) -> Tuple[int, str]:
    """(number of non-separator lines above the header, delimiter)."""
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        index = -1
        for line in f:
            if line.strip().startswith("---"):
                continue
            index += 1
            if index >= 50:
                break
            lower = line.strip().lower()
            if not lower or lower.startswith(layout.banner_prefixes):
                continue
            counts = {d: lower.count(d) for d in DELIMITERS}
            delimiter = max(counts, key=counts.get)
            matches = sum(1 for kw in layout.header_keywords if kw in lower)
            if matches >= layout.min_keywords and counts[delimiter] >= layout.min_delimiters:
                return index, delimiter
    raise ValueError("Could not find the header row: is this the right file category (CDR / IPDR / GPRS)?")


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    """Drop blank lines; every value as text without spaces and stray quotes."""
    df = df.dropna(how="all").reset_index(drop=True)
    for col in df.columns:
        df[col] = df[col].astype(str).str.strip().str.strip("'")
    return df


def _read_text(path: str, layout: Layout, chunk_rows: Optional[int]) -> Iterator[pd.DataFrame]:
    header_index, delimiter = _find_text_header(path, layout)
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        skipped = 0
        header = ""
        for line in f:
            if line.strip().startswith("---"):
                continue
            if skipped == header_index:
                header = line
                break
            skipped += 1
        options = dict(
            skipinitialspace=True, sep=delimiter, on_bad_lines="skip",
            low_memory=False, dtype=str, index_col=False,
        )
        source = _TableText(f, header, layout.footer_keywords)
        if chunk_rows is None:
            yield _clean(pd.read_csv(source, **options))
            return
        with pd.read_csv(source, chunksize=chunk_rows, **options) as reader:
            for chunk in reader:
                yield _clean(chunk)


def _read_excel(path: str, layout: Layout) -> pd.DataFrame:
    xls = pd.ExcelFile(path)
    sheet = xls.sheet_names[0]
    for name in xls.sheet_names:
        if len(pd.read_excel(xls, sheet_name=name, header=None, nrows=40).dropna(how="all")) > 0:
            sheet = name
            break

    top = pd.read_excel(xls, sheet_name=sheet, header=None, nrows=40)
    best, best_score = 0, -1
    for idx, row in top.iterrows():
        values: List[str] = [
            str(v).strip().lower() for v in row.values if pd.notna(v) and str(v).strip() != ""
        ]
        if len(values) < 2:
            continue
        if layout.excel_banner_prefixes and " ".join(values).startswith(layout.excel_banner_prefixes):
            continue
        score = sum(1 for kw in layout.header_keywords if any(kw in v for v in values))
        if score > best_score:
            best, best_score = idx, score

    df = pd.read_excel(xls, sheet_name=sheet, skiprows=best, dtype=str)
    footer = re.compile("|".join(re.escape(k) for k in layout.footer_keywords), re.IGNORECASE)
    is_footer = pd.Series(False, index=df.index)
    for col in df.columns:
        is_footer |= df[col].astype("string").str.contains(footer, regex=True).fillna(False).astype(bool)
    if is_footer.any():
        df = df.loc[: is_footer.idxmax()].iloc[:-1]
    return _clean(df)


def read_table(path: str, layout: Layout, chunk_rows: Optional[int] = None) -> Iterator[pd.DataFrame]:
    """Non-empty batches of the file's table, all values as text.
    Raises ValueError when there is no header or no data."""
    found = False
    if path.lower().endswith(EXCEL_EXTENSIONS):
        df = _read_excel(path, layout)
        step = chunk_rows or max(len(df), 1)
        batches = (df.iloc[i : i + step].reset_index(drop=True) for i in range(0, len(df), step))
    else:
        batches = _read_text(path, layout, chunk_rows)
    for batch in batches:
        if len(batch):
            found = True
            yield batch
    if not found:
        raise ValueError("No valid data rows found after parsing.")
