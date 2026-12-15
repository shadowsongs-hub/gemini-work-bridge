"""Pack raw files into one flat bundle folder with a manifest and a summary.

The pack logic is stdlib only (plus the package's own ``payload`` and
``bundle_check`` helpers): it copies source files into ``--out`` under
deterministic unique names, writes ``manifest.csv``, runs the offline bundle
checks and builds a bounded per-file summary for the job brief.
"""

import csv
import gzip
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from gemini_work_bridge.bundle_check import _is_manifest, check_bundle
from gemini_work_bridge.errors import BundleCheckError
from gemini_work_bridge.payload import write_csv

PACK_CHECK_NAMES = ("unique-names", "manifest", "size", "secrets")
MANIFEST_NAME = "manifest.csv"
MANIFEST_FIELDS = ("name", "source", "window", "size_bytes")

MAX_FILES = 200
MAX_PREVIEW_BYTES = 32 * 1024
MAX_SCANNED_ROWS = 10000
MAX_COLUMNS = 30
MAX_COLUMN_CHARS = 64
MAX_ENUM_FIELDS = 10
MAX_ENUM_VALUES = 8
MAX_ENUM_CHARS = 40
MAX_SAMPLES = 3
MAX_SAMPLE_CHARS = 160
TEXT_HEAD_BYTES = 8192


class PackError(Exception):
    """A pack precondition or input error (exit 1)."""


class PackUsageError(Exception):
    """A pack usage error (exit 2)."""


@dataclass(frozen=True)
class _Source:
    path: Path
    origin: str


def _collect_sources(src_paths):
    """Return source files in ``--src`` order, then relative path order."""
    sources = []
    seen = set()
    for src in src_paths:
        path = Path(src)
        if path.is_dir():
            root_name = path.resolve().name or path.name
            entries = []
            for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
                dirnames.sort()
                for filename in sorted(filenames):
                    full = Path(dirpath) / filename
                    if full.is_file():
                        entries.append((full.relative_to(path).as_posix(), full))
            entries.sort(key=lambda item: item[0])
            for rel, full in entries:
                resolved = full.resolve()
                if resolved in seen:
                    raise PackUsageError(
                        f"--src values name the same file: {full.as_posix()}"
                    )
                seen.add(resolved)
                sources.append(_Source(full, f"{root_name}/{rel}"))
        elif path.is_file():
            resolved = path.resolve()
            if resolved in seen:
                raise PackUsageError(f"--src values name the same file: {path}")
            seen.add(resolved)
            sources.append(_Source(path, path.name))
        else:
            raise PackError(f"--src path does not exist: {src}")
    return sources


def _split_suffix(name):
    lower = name.casefold()
    if lower.endswith(".jsonl.gz"):
        return name[: -len(".jsonl.gz")], name[-len(".jsonl.gz") :]
    suffix = Path(name).suffix
    if suffix:
        return name[: -len(suffix)], suffix
    return name, ""


def _assign_names(sources):
    """Assign deterministic unique names per design D5."""
    counts = {}
    for source in sources:
        key = source.path.name.casefold()
        counts[key] = counts.get(key, 0) + 1
    seen = set()
    planned = []
    for source in sources:
        basename = source.path.name
        if counts[basename.casefold()] > 1:
            candidate = source.origin.replace("/", "__")
        else:
            candidate = basename
        if candidate.casefold() in seen:
            stem, suffix = _split_suffix(candidate)
            counter = 2
            while f"{stem}__{counter}{suffix}".casefold() in seen:
                counter += 1
            candidate = f"{stem}__{counter}{suffix}"
        if _is_manifest(Path(candidate)):
            raise PackError(
                f"source file {source.origin!r} packs to {candidate!r}, a "
                "manifest name; rename it before packing"
            )
        seen.add(candidate.casefold())
        planned.append((source, candidate))
    return planned


def _cut(text, limit):
    return text if len(text) <= limit else text[:limit]


def _cut_sample(line):
    line = line.rstrip("\r\n")
    if len(line) > MAX_SAMPLE_CHARS:
        return line[:MAX_SAMPLE_CHARS] + "…"
    return line


def _count_lines(path, compressed=False):
    opener = gzip.open if compressed else open
    try:
        with opener(path, "rt", encoding="utf-8", errors="replace") as fh:
            return sum(1 for _ in fh)
    except (OSError, EOFError):
        return 0


def _is_text(path):
    try:
        with path.open("rb") as fh:
            head = fh.read(TEXT_HEAD_BYTES)
    except OSError:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _add_enum(enum_values, field, value):
    values = enum_values.setdefault(field, set())
    if values is None:
        return
    values.add(_cut(value, MAX_ENUM_CHARS))
    if len(values) > MAX_ENUM_VALUES:
        enum_values[field] = None


def _build_enums(enum_values, field_order):
    enums = {}
    for field in field_order:
        values = enum_values.get(field)
        if not values:
            continue
        enums[field] = sorted(values)
        if len(enums) >= MAX_ENUM_FIELDS:
            break
    return enums


def _summarize_csv(path, secrets_ok):
    line_count = _count_lines(path)
    columns = []
    enum_values = {}
    samples = []
    scanned_rows = 0
    try:
        with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            header_line = fh.readline()
            header = next(csv.reader([header_line]), []) if header_line else []
            columns = [_cut(cell, MAX_COLUMN_CHARS) for cell in header[:MAX_COLUMNS]]
            for raw in fh:
                if scanned_rows >= MAX_SCANNED_ROWS:
                    break
                line = raw.rstrip("\r\n")
                if len(samples) < MAX_SAMPLES:
                    samples.append(_cut_sample(line))
                row = next(csv.reader([line]), [])
                scanned_rows += 1
                for index, column in enumerate(columns):
                    cell = row[index] if index < len(row) else ""
                    _add_enum(enum_values, column, cell)
    except OSError:
        pass
    preview = {"columns": columns}
    if secrets_ok:
        preview["enums"] = _build_enums(enum_values, columns)
        preview["samples"] = samples
    preview["scanned_rows"] = scanned_rows
    return "csv", line_count, preview


def _iter_jsonl_lines(path):
    compressed = path.name.casefold().endswith(".gz")
    opener = gzip.open if compressed else open
    try:
        with opener(path, "rt", encoding="utf-8", errors="replace") as fh:
            yield from fh
    except (OSError, EOFError):
        return


def _enum_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value
    return None


def _summarize_jsonl(path, secrets_ok):
    compressed = path.name.casefold().endswith(".gz")
    line_count = _count_lines(path, compressed=compressed)
    keys = []
    enum_values = {}
    samples = []
    scanned_rows = 0
    invalid_lines = 0
    for raw in _iter_jsonl_lines(path):
        if scanned_rows >= MAX_SCANNED_ROWS:
            break
        line = raw.rstrip("\r\n")
        if not line.strip():
            continue
        if len(samples) < MAX_SAMPLES:
            samples.append(_cut_sample(line))
        scanned_rows += 1
        try:
            record = json.loads(line)
        except ValueError:
            invalid_lines += 1
            continue
        if not isinstance(record, dict):
            invalid_lines += 1
            continue
        for key in record:
            cut_key = _cut(str(key), MAX_COLUMN_CHARS)
            if cut_key not in keys and len(keys) < MAX_COLUMNS:
                keys.append(cut_key)
            if cut_key in keys:
                value = _enum_value(record[key])
                if value is not None:
                    _add_enum(enum_values, cut_key, value)
    preview = {"keys": keys}
    if secrets_ok:
        preview["enums"] = _build_enums(enum_values, keys)
        preview["samples"] = samples
    preview["scanned_rows"] = scanned_rows
    preview["invalid_lines"] = invalid_lines
    return "jsonl", line_count, preview


def _summarize_text(path, secrets_ok):
    line_count = _count_lines(path)
    samples = []
    preview = {}
    if secrets_ok:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    if len(samples) >= MAX_SAMPLES:
                        break
                    samples.append(_cut_sample(raw))
        except OSError:
            pass
        preview["samples"] = samples
    return "text", line_count, preview


def _summarize(path, secrets_ok):
    name = path.name.casefold()
    if name.endswith(".csv"):
        return _summarize_csv(path, secrets_ok)
    if name.endswith(".jsonl") or name.endswith(".jsonl.gz"):
        return _summarize_jsonl(path, secrets_ok)
    if _is_text(path):
        return _summarize_text(path, secrets_ok)
    return "binary", None, {}


def _summary_files(copied, secrets_ok):
    """Build the capped per-file summary list in name order (design D8)."""
    ordered = sorted(copied, key=lambda item: item[0])
    budget = 0
    entries = []
    for name, source, size, path in ordered[:MAX_FILES]:
        kind, line_count, preview = _summarize(path, secrets_ok)
        entry = {
            "name": name,
            "source": source,
            "size_bytes": size,
            "kind": kind,
            "line_count": line_count,
        }
        if kind != "binary":
            encoded = len(json.dumps(preview, ensure_ascii=False).encode("utf-8"))
            if budget + encoded <= MAX_PREVIEW_BYTES:
                entry.update(preview)
                budget += encoded
            else:
                entry["preview_omitted"] = True
        entries.append(entry)
    return entries


def pack_bundle(src_paths, out, *, source_label=None, window=None, skip=()):
    """Pack sources into *out*, write ``manifest.csv`` and run the checks."""
    out_path = Path(out)
    if out_path.exists():
        if not out_path.is_dir():
            raise PackError(f"--out {out} exists and is not a folder")
        if any(out_path.iterdir()):
            raise PackError(f"--out {out} is not empty; use a new or empty folder")
    sources = _collect_sources(src_paths)
    planned = _assign_names(sources)
    out_path.mkdir(parents=True, exist_ok=True)

    rows = []
    copied = []
    for source, name in planned:
        dest = out_path / name
        shutil.copyfile(source.path, dest)
        size = dest.stat().st_size
        source_field = source_label or source.origin
        rows.append(
            {
                "name": name,
                "source": source_field,
                "window": window or "",
                "size_bytes": size,
            }
        )
        copied.append((name, source_field, size, dest))
    rows.sort(key=lambda row: row["name"])
    write_csv(rows, out_path / MANIFEST_NAME, fieldnames=list(MANIFEST_FIELDS))

    report = check_bundle(out_path, "", expected_outputs=(), skip=skip)
    checks = {
        name: state for name, state in report.checks.items() if name != "outputs-named"
    }
    secrets_ok = report.checks.get("secrets") == "pass"
    summary = {
        "state": "ok" if report.ok else "error",
        "out": str(out),
        "manifest": str(out_path / MANIFEST_NAME),
        "files_total": len(copied),
        "total_bytes": sum(item[2] for item in copied),
        "checks": checks,
        "failures": [dict(failure) for failure in report.failures],
        "waived": list(report.waived),
        "files": _summary_files(copied, secrets_ok),
        "files_truncated": len(copied) > MAX_FILES,
    }
    if not report.ok:
        summary["error"] = str(BundleCheckError(report))
    return summary
