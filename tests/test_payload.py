"""Payload writer tests: size guard, CSV/JSONL/SQLite writers, input scan."""

import csv
import gzip
import json
import sqlite3

import pytest

from gemini_work_bridge.errors import PayloadTooLargeError
from gemini_work_bridge.payload import (
    check_bundle_size,
    inputs_from_dir,
    write_csv,
    write_jsonl,
    write_sqlite,
)


@pytest.mark.parametrize(
    "size,raises",
    [(9, False), (10, True)],
)
def test_payload_bundle_size_guard(tmp_path, size, raises):
    (tmp_path / "data.bin").write_bytes(b"x" * size)
    if raises:
        with pytest.raises(PayloadTooLargeError) as exc:
            check_bundle_size(tmp_path, limit=10)
        assert "10" in str(exc.value) and str(size) in str(exc.value)
    else:
        assert check_bundle_size(tmp_path, limit=10) == 9


def test_payload_write_sqlite_roundtrip_and_bad_identifier(tmp_path):
    path = tmp_path / "runs.db"
    write_sqlite({"runs": [{"id": 1, "name": "a"}]}, path)

    conn = sqlite3.connect(path)
    try:
        assert conn.execute("SELECT * FROM runs").fetchall() == [(1, "a")]
    finally:
        conn.close()

    with pytest.raises(ValueError):
        write_sqlite({"x; DROP": [{"id": 1}]}, tmp_path / "bad.db")
    with pytest.raises(ValueError):
        write_sqlite({"runs": [{"x; DROP": 1}]}, tmp_path / "bad2.db")


@pytest.mark.parametrize("suffix", ["a.jsonl", "a.jsonl.gz"])
def test_payload_write_jsonl_plain_and_gzip(tmp_path, suffix):
    path = tmp_path / suffix
    write_jsonl([{"id": 1}, {"id": 2}], path)

    opener = gzip.open if suffix.endswith(".gz") else open
    with opener(path, "rt") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    assert rows == [{"id": 1}, {"id": 2}]


def test_payload_write_csv_roundtrip(tmp_path):
    path = tmp_path / "rows.csv"
    write_csv([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}], path)

    with path.open(newline="") as fh:
        assert list(csv.DictReader(fh)) == [
            {"id": "1", "name": "a"},
            {"id": "2", "name": "b"},
        ]


def test_payload_inputs_from_dir(tmp_path):
    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.db").write_bytes(b"")

    assert [i.path for i in inputs_from_dir(tmp_path)] == [
        "data/a.csv",
        "data/sub/b.db",
    ]
