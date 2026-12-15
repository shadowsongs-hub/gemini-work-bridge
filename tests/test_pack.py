"""Unit tests for the pack module and the ``pack`` CLI command (tmp_path only)."""

import csv
import gzip
import json

import pytest
from click.testing import CliRunner

from gemini_work_bridge.bundle_check import CHECK_NAMES, check_bundle
from gemini_work_bridge.cli.main import EXIT_ERROR, EXIT_OK, cli
from gemini_work_bridge.pack import PACK_CHECK_NAMES, PackError, pack_bundle


def _last_json(result):
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    assert len(lines) == 1, result.stdout
    payload = json.loads(lines[-1])
    assert isinstance(payload, dict), payload
    return payload


def _entry(summary, name):
    return next(entry for entry in summary["files"] if entry["name"] == name)


def test_pack_collisions_are_named_and_deterministic(tmp_path):
    """TC1: colliding basenames take path-based names, reproducibly."""
    src = tmp_path / "logs"
    for sub in ("a", "b", "c"):
        (src / sub).mkdir(parents=True)
    (src / "a" / "transcript.jsonl").write_text('{"x": 1}\n')
    (src / "b" / "Transcript.jsonl").write_text('{"x": 2}\n')
    (src / "c" / "x.csv").write_text("a\n1\n")

    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"
    first = pack_bundle([src], out1)
    second = pack_bundle([src], out2)

    assert first["state"] == "ok"
    assert second["state"] == "ok"
    names = sorted(path.name for path in out1.iterdir())
    assert names == [
        "logs__a__transcript.jsonl",
        "logs__b__Transcript.jsonl",
        "manifest.csv",
        "x.csv",
    ]
    assert sorted(path.name for path in out2.iterdir()) == names


def test_pack_path_names_still_colliding_get_counter_before_full_suffix(tmp_path):
    """TC2: a casefold collision after the path name adds __2 before .jsonl.gz."""
    upper = tmp_path / "Logs"
    lower = tmp_path / "logs"
    upper.mkdir()
    lower.mkdir()
    data = gzip.compress(b'{"a": 1}\n')
    (upper / "x.jsonl.gz").write_bytes(data)
    (lower / "x.jsonl.gz").write_bytes(data)

    out = tmp_path / "out"
    summary = pack_bundle([upper, lower], out)

    assert summary["state"] == "ok"
    names = sorted(path.name for path in out.iterdir())
    assert names == [
        "Logs__x.jsonl.gz",
        "logs__x__2.jsonl.gz",
        "manifest.csv",
    ]


@pytest.mark.parametrize("name", ["manifest.csv", "foo_manifest.csv"])
def test_pack_rejects_manifest_named_source(tmp_path, name):
    """TC3: a source that would be a manifest name is an error naming the file."""
    src = tmp_path / "data"
    src.mkdir()
    (src / name).write_text("name\n")

    out = tmp_path / "out"
    with pytest.raises(PackError) as excinfo:
        pack_bundle([src], out)

    assert name in str(excinfo.value)
    assert not out.exists()


def test_pack_rejects_non_empty_out_before_copying(tmp_path):
    """TC4: a non-empty --out fails before any file is copied."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("a")
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("keep")

    with pytest.raises(PackError):
        pack_bundle([src], out)

    assert sorted(path.name for path in out.iterdir()) == ["keep.txt"]


def test_pack_manifest_fields_and_checks(tmp_path):
    """TC5: manifest header, sorted rows, source label/origin, window, checks."""
    src = tmp_path / "src"
    (src / "sub").mkdir(parents=True)
    (src / "sub" / "a.csv").write_text("id\n1\n")
    (src / "b.txt").write_text("hello\n")

    labeled = tmp_path / "labeled"
    summary = pack_bundle([src], labeled, source_label="label-x", window="W1")
    assert summary["state"] == "ok"
    with (labeled / "manifest.csv").open(newline="") as fh:
        reader = csv.DictReader(fh)
        assert reader.fieldnames == ["name", "source", "window", "size_bytes"]
        rows = list(reader)
    assert [row["name"] for row in rows] == ["a.csv", "b.txt"]
    assert all(row["source"] == "label-x" for row in rows)
    assert all(row["window"] == "W1" for row in rows)
    assert rows[1]["size_bytes"] == str((labeled / "b.txt").stat().st_size)

    plain = tmp_path / "plain"
    pack_bundle([src], plain)
    text = (plain / "manifest.csv").read_text()
    assert str(tmp_path) not in text
    with (plain / "manifest.csv").open(newline="") as fh:
        plain_rows = {row["name"]: row for row in csv.DictReader(fh)}
    assert "manifest.csv" not in plain_rows
    assert plain_rows["a.csv"]["source"] == "src/sub/a.csv"
    assert plain_rows["b.txt"]["source"] == "src/b.txt"
    assert plain_rows["b.txt"]["window"] == ""

    report = check_bundle(plain, "", expected_outputs=())
    assert report.checks["unique-names"] == "pass"
    assert report.checks["manifest"] == "pass"


def test_pack_summary_csv_enums_caps_and_samples(tmp_path):
    """TC6: CSV columns, low-cardinality enums, samples and caps."""
    src = tmp_path / "src"
    src.mkdir()
    statuses = ["alpha", "beta", "gamma"]
    lines = ["id,status"] + [f"id-{index},{statuses[index % 3]}" for index in range(50)]
    (src / "status.csv").write_text("\n".join(lines) + "\n")
    wide_header = ",".join(f"c{index:03d}_" + "x" * 70 for index in range(200))
    (src / "wide.csv").write_text(wide_header + "\n" + ",".join("1" * 200) + "\n")
    long_line = "a," + "y" * 500
    (src / "long.csv").write_text("a,b\n" + long_line + "\n")

    out = tmp_path / "out"
    summary = pack_bundle([src], out)

    status = _entry(summary, "status.csv")
    assert status["kind"] == "csv"
    assert status["columns"] == ["id", "status"]
    assert status["enums"] == {"status": ["alpha", "beta", "gamma"]}
    assert len(status["samples"]) == 3
    assert status["line_count"] == 51
    assert status["scanned_rows"] == 50

    wide = _entry(summary, "wide.csv")
    assert len(wide["columns"]) == 30
    assert all(len(column) <= 64 for column in wide["columns"])

    long = _entry(summary, "long.csv")
    assert long["samples"][0] == long_line[:160] + "…"


def test_pack_summary_jsonl_and_gzip_enums_invalid_lines(tmp_path):
    """TC7: JSONL keys order, enums and invalid line count, plain and gzipped."""
    content = (
        '{"name": "a", "flag": true, "count": 1}\n'
        '{"name": "b", "flag": false, "count": 2}\n'
        "{not json\n"
    )
    src = tmp_path / "src"
    src.mkdir()
    (src / "data.jsonl").write_text(content)
    (src / "data.jsonl.gz").write_bytes(gzip.compress(content.encode()))

    out = tmp_path / "out"
    summary = pack_bundle([src], out)

    for name in ("data.jsonl", "data.jsonl.gz"):
        entry = _entry(summary, name)
        assert entry["kind"] == "jsonl"
        assert entry["keys"] == ["name", "flag", "count"]
        assert entry["enums"]["name"] == ["a", "b"]
        assert entry["enums"]["flag"] == ["false", "true"]
        assert entry["enums"]["count"] == ["1", "2"]
        assert entry["invalid_lines"] == 1
        assert entry["scanned_rows"] == 3
        assert entry["line_count"] == 3


def test_pack_summary_text_and_binary(tmp_path):
    """TC8: markdown is text with samples; non-UTF-8 bytes are binary."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "notes.md").write_text("# Title\nalpha\n")
    (src / "blob.bin").write_bytes(b"\xff\xfe\x00\x01")

    summary = pack_bundle([src], tmp_path / "out")

    notes = _entry(summary, "notes.md")
    assert notes["kind"] == "text"
    assert notes["samples"] == ["# Title", "alpha"]
    assert notes["line_count"] == 2

    blob = _entry(summary, "blob.bin")
    assert blob["kind"] == "binary"
    assert blob["line_count"] is None
    assert "samples" not in blob


def test_pack_summary_file_cap_and_preview_budget(tmp_path):
    """TC9: 300 files cap at 200 entries and previews stop at the budget."""
    src = tmp_path / "src"
    src.mkdir()
    content = "z" * 500 + "\n"
    for index in range(300):
        (src / f"f{index:03d}.txt").write_text(content)

    summary = pack_bundle([src], tmp_path / "out")

    assert summary["files_total"] == 300
    assert summary["files_truncated"] is True
    assert len(summary["files"]) == 200
    omitted = [entry for entry in summary["files"] if entry.get("preview_omitted")]
    assert omitted
    assert all("samples" not in entry for entry in omitted)
    assert all("samples" in entry for entry in summary["files"] if entry not in omitted)
    assert len(json.dumps(summary)) < 120_000


def test_pack_secrets_hides_enums_and_samples(tmp_path):
    """TC10: a secret fails the check and no entry carries enums or samples."""
    token = "ghp_" + "A" * 36
    src = tmp_path / "src"
    src.mkdir()
    (src / "creds.txt").write_text(f"x\n{token}\n")
    (src / "status.csv").write_text("status\nalpha\nbeta\n")

    out = tmp_path / "out"
    summary = pack_bundle([src], out)

    assert summary["state"] == "error"
    assert summary["checks"]["secrets"] == "fail"
    assert summary["failures"]
    assert token not in json.dumps(summary)
    for entry in summary["files"]:
        assert "enums" not in entry
        assert "samples" not in entry

    waived = pack_bundle([src], tmp_path / "out-waived", skip=("secrets",))
    assert waived["state"] == "ok"
    assert waived["waived"] == ["secrets"]
    assert waived["checks"]["secrets"] == "waived"
    for entry in waived["files"]:
        assert "enums" not in entry
        assert "samples" not in entry


def test_cli_pack_passes_and_check_accepts_out(tmp_path):
    """TC1: a clean pack exits 0 with no credentials and check passes."""
    runner = CliRunner()
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.csv").write_text("id\n1\n")
    out = tmp_path / "out"

    result = runner.invoke(cli, ["pack", "--src", str(src), "--out", str(out)], env={})
    assert result.exit_code == EXIT_OK, result.output
    payload = _last_json(result)
    assert payload["state"] == "ok"
    assert set(payload["checks"]) == set(PACK_CHECK_NAMES)
    assert set(payload["checks"].values()) == {"pass"}
    assert "outputs-named" not in payload["checks"]
    assert payload["manifest"] == str(out / "manifest.csv")
    assert payload["out"] == str(out)

    checked = runner.invoke(
        cli, ["check", "--data-dir", str(out), "--prompt", "x"], env={}
    )
    assert checked.exit_code == EXIT_OK, checked.output
    assert set(CHECK_NAMES) >= set(_last_json(checked)["checks"])


def test_cli_pack_secret_fails_and_waives(tmp_path):
    """TC2 and TC3: secret failure keeps files; waiver passes; bad skip is 2."""
    runner = CliRunner()
    token = "ghp_" + "B" * 36
    src = tmp_path / "src"
    src.mkdir()
    (src / "creds.txt").write_text(f"x\n{token}\n")
    out = tmp_path / "out"

    failed = runner.invoke(cli, ["pack", "--src", str(src), "--out", str(out)], env={})
    assert failed.exit_code == EXIT_ERROR, failed.output
    payload = _last_json(failed)
    assert payload["state"] == "error"
    assert payload["failures"][0]["file"].endswith("creds.txt")
    assert payload["failures"][0]["line"] == 2
    assert token not in failed.stdout + failed.stderr
    assert (out / "creds.txt").is_file()

    waived = runner.invoke(
        cli,
        [
            "pack",
            "--src",
            str(src),
            "--out",
            str(tmp_path / "out-waived"),
            "--skip-check",
            "secrets",
        ],
        env={},
    )
    assert waived.exit_code == EXIT_OK, waived.output
    waived_payload = _last_json(waived)
    assert waived_payload["waived"] == ["secrets"]

    bad = runner.invoke(
        cli,
        [
            "pack",
            "--src",
            str(src),
            "--out",
            str(tmp_path / "out-bad"),
            "--skip-check",
            "outputs-named",
        ],
        env={},
    )
    assert bad.exit_code == 2
    assert bad.stdout.strip() == ""


def test_cli_pack_usage_errors(tmp_path):
    """TC4: missing --src/--out and duplicate sources are usage errors."""
    runner = CliRunner()
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("a")
    out = tmp_path / "out"

    no_src = runner.invoke(cli, ["pack", "--out", str(out)], env={})
    assert no_src.exit_code == 2
    assert no_src.stdout.strip() == ""

    no_out = runner.invoke(cli, ["pack", "--src", str(src)], env={})
    assert no_out.exit_code == 2
    assert no_out.stdout.strip() == ""

    duplicate = runner.invoke(
        cli,
        ["pack", "--src", str(src), "--src", str(src / "a.txt"), "--out", str(out)],
        env={},
    )
    assert duplicate.exit_code == 2
    assert duplicate.stdout.strip() == ""
