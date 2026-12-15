"""Stdlib bundle writers and the 100 MB guard.

The Gemini sandbox has no pandas or pyarrow, so writers are stdlib only:
CSV, JSONL (``.jsonl``, ``.jsonl.gz``) and SQLite.
"""

import csv
import gzip
import json
import logging
import re
import sqlite3
from pathlib import Path

from gemini_work_bridge.contract import JobInput
from gemini_work_bridge.errors import PayloadTooLargeError

logger = logging.getLogger(__name__)

MAX_BUNDLE_BYTES = 100 * 1024 * 1024

_PREFERRED_SUFFIXES = (
    ".jsonl.gz",
    ".csv",
    ".jsonl",
    ".db",
    ".sqlite",
    ".json",
    ".txt",
    ".md",
)
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def bundle_size(path):
    """Sum file sizes under ``path`` (a file counts its own size)."""
    path = Path(path)
    if path.is_file():
        return path.stat().st_size
    if not path.is_dir():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def check_bundle_size(path, limit=MAX_BUNDLE_BYTES):
    """Return the bundle size, raising PayloadTooLargeError at/over ``limit``.

    A file outside the preferred stdlib formats only logs a warning (the
    architecture says "prefer", not "only").
    """
    path = Path(path)
    if path.is_dir():
        for file_path in sorted(p for p in path.rglob("*") if p.is_file()):
            if not file_path.name.endswith(_PREFERRED_SUFFIXES):
                logger.warning(
                    "gemini-bridge payload file %s is not in a preferred "
                    "stdlib format (.csv/.jsonl/.jsonl.gz/.db/.sqlite/.json/.txt/.md)",
                    file_path,
                )
    size = bundle_size(path)
    if size >= limit:
        raise PayloadTooLargeError(
            f"payload bundle is {size} bytes, at or above the limit of {limit} bytes",
            size=size,
            limit=limit,
        )
    return size


def write_csv(rows, path, fieldnames=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = list(rows)
    if fieldnames is None:
        fieldnames = list(rows[0].keys()) if rows else []
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        if fieldnames:
            writer.writeheader()
            writer.writerows(rows)
    return path


def write_jsonl(records, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "wt") as fh:
        for record in records:
            if isinstance(record, str):
                fh.write(record + "\n")
            else:
                fh.write(json.dumps(record, default=str) + "\n")
    return path


def _check_identifier(name, kind):
    if not _IDENTIFIER_RE.match(name or ""):
        raise ValueError(
            f"invalid {kind} name {name!r}: must match {_IDENTIFIER_RE.pattern}"
        )


def write_sqlite(tables, path):
    """Write one SQLite table per mapping key; all values bound as parameters."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        for table, rows in tables.items():
            _check_identifier(table, "table")
            rows = list(rows)
            if not rows:
                continue
            columns = list(rows[0].keys())
            for column in columns:
                _check_identifier(column, "column")
            quoted_table = f'"{table}"'
            conn.execute(f"DROP TABLE IF EXISTS {quoted_table}")
            column_sql = ", ".join(f'"{c}"' for c in columns)
            conn.execute(f"CREATE TABLE {quoted_table} ({column_sql})")
            placeholders = ", ".join("?" for _ in columns)
            conn.executemany(
                f"INSERT INTO {quoted_table} ({column_sql}) VALUES ({placeholders})",
                [[row.get(c) for c in columns] for row in rows],
            )
        conn.commit()
    finally:
        conn.close()
    return path


def inputs_from_dir(local_data_dir):
    """Build JobInput entries for every file under ``local_data_dir``."""
    base = Path(local_data_dir)
    inputs = []
    if base.is_dir():
        for file_path in sorted(p for p in base.rglob("*") if p.is_file()):
            rel = file_path.relative_to(base).as_posix()
            inputs.append(JobInput(path=f"data/{rel}"))
    return inputs
