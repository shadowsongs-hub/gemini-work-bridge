"""Mechanical bundle checks that run before a submit uploads anything.

Five named checks run in order and every failure is reported, not only the
first (design D1-D7). The checks are mechanical rules the gemini-bridge-job
skill lists for LLM callers; Airflow and agents call the CLI and never read the
skill, so the rules live in code here.
"""

import csv
import gzip
import re
from dataclasses import dataclass, field
from pathlib import Path

from gemini_work_bridge.errors import PayloadTooLargeError
from gemini_work_bridge.payload import MAX_BUNDLE_BYTES, check_bundle_size

CHECK_NAMES = ("unique-names", "manifest", "size", "secrets", "outputs-named")

# Design D6: one alternation with a named group per pattern. Each group maps to
# a ``kind``; two groups can share a kind (the OAuth refresh-token forms).
_SECRET_PATTERNS = (
    (
        "github-token",
        r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})",
    ),
    ("sk-key", r"\bsk-[A-Za-z0-9_-]{20,}"),
    ("aws-access-key-id", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    (
        "aws-secret-access-key",
        r"(?i:aws_secret_access_key[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9/+]{40}\b)",
    ),
    (
        "oauth-refresh-token",
        r"(?i:refresh_token[\"']?\s*[:=]\s*[\"'][^\"'\s]{8,}[\"'])",
    ),
    ("oauth-refresh-token", r"\b1//[0-9A-Za-z_-]{20,}"),
)

_SECRET_RE = re.compile(
    "|".join(
        f"(?P<p{index}>{pattern})"
        for index, (_kind, pattern) in enumerate(_SECRET_PATTERNS)
    )
)
_SECRET_KINDS = {
    f"p{index}": kind for index, (kind, _pattern) in enumerate(_SECRET_PATTERNS)
}

# D6: a private key is only a key when a base64 body follows the header. The
# header alone is not evidence: transcripts quote placeholders like
# ``-----BEGIN RSA PRIVATE KEY-----...``.
_PRIVATE_KEY_HEADER_RE = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")
_BASE64_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="
)
_PRIVATE_KEY_BODY_MIN = 64
_MANIFEST_NAME_COLUMNS = frozenset(
    {"file", "filename", "file_name", "name", "path", "filepath", "file_path"}
)


@dataclass(frozen=True)
class BundleCheckReport:
    """The result of :func:`check_bundle`: every failure, and the check states."""

    failures: list = field(default_factory=list)
    waived: list = field(default_factory=list)
    checks: dict = field(default_factory=dict)

    @property
    def ok(self):
        return not self.failures

    def to_dict(self):
        return {
            "checks": dict(self.checks),
            "failures": [dict(failure) for failure in self.failures],
            "waived": list(self.waived),
        }


def check_bundle(
    data_dir,
    prompt,
    expected_outputs=(),
    skip=(),
    size_limit=MAX_BUNDLE_BYTES,
):
    """Run every named check and return a :class:`BundleCheckReport`.

    ``expected_outputs`` is a sequence of output names (strings). ``skip`` names
    checks to waive; a waived check does not run and is recorded in ``waived``.
    """
    base = Path(data_dir)
    files = (
        sorted(path for path in base.rglob("*") if path.is_file())
        if base.is_dir()
        else []
    )
    skipped = set(skip)

    runners = {
        "unique-names": lambda: _check_unique_names(base, files),
        "manifest": lambda: _check_manifest(base, files),
        "size": lambda: _check_size(base, size_limit),
        "secrets": lambda: _check_secrets(base, files, prompt),
        "outputs-named": lambda: _check_outputs_named(prompt, expected_outputs),
    }

    checks = {}
    failures = []
    for name in CHECK_NAMES:
        if name in skipped:
            checks[name] = "waived"
            continue
        found = runners[name]()
        checks[name] = "fail" if found else "pass"
        failures.extend(found)

    return BundleCheckReport(
        failures=failures,
        waived=sorted(skipped),
        checks=checks,
    )


def _display(base, path):
    return f"data/{path.relative_to(base).as_posix()}"


def _display_dir(base, directory):
    if directory == base:
        return "data"
    return f"data/{directory.relative_to(base).as_posix()}"


def _check_unique_names(base, files):
    """D4: basenames must be unique after flattening and case folding."""
    groups = {}
    for path in files:
        groups.setdefault(path.name.casefold(), []).append(path)
    failures = []
    for name in sorted(groups):
        paths = groups[name]
        if len(paths) < 2:
            continue
        failures.append(
            {
                "check": "unique-names",
                "message": (
                    "file names collide after flattening and case folding: " + name
                ),
                "name": name,
                "files": sorted(_display(base, path) for path in paths),
            }
        )
    return failures


def _is_manifest(path):
    name = path.name.casefold()
    return name == "manifest.csv" or name.endswith("_manifest.csv")


def _read_manifest(path):
    """Return ``(header, records)`` of a CSV manifest; ``(None, [])`` on error."""
    try:
        with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
            if header is None:
                return None, []
            return header, list(reader)
    except OSError:
        return None, []


def _name_column(header):
    """Return the index of the name column, or ``None`` when there is none."""
    if not header:
        return None
    for index, cell in enumerate(header):
        if cell.strip().casefold() in _MANIFEST_NAME_COLUMNS:
            return index
    return None


def _count_data_rows(records, manifest_names):
    """Count data rows a manifest describes, skipping blanks and self-rows."""
    count = 0
    for record in records:
        if not any(cell.strip() for cell in record):
            continue
        first = record[0].strip() if record else ""
        if first and Path(first).name.casefold() in manifest_names:
            continue
        count += 1
    return count


def _manifest_scope(path):
    """D1: the sibling folder of the same stem, else the manifest's own folder."""
    name = path.name.casefold()
    stem = name[: -len("_manifest.csv")] if name.endswith("_manifest.csv") else ""
    if stem:
        try:
            children = list(path.parent.iterdir())
        except OSError:
            children = []
        for child in children:
            if child.is_dir() and child.name.casefold() == stem:
                return child, True
    return path.parent, False


def _in_scope(path, scope, recursive):
    """Whether ``path`` belongs to a scope folder under its recursion mode."""
    if path.parent == scope:
        return True
    return recursive and scope in path.parents


def _entry_matches(entry, scope_rel, manifest_rel, basename):
    """D3: an entry matches a scope file by scope path, manifest path or basename."""
    folded = entry.casefold()
    if folded == scope_rel or folded == manifest_rel:
        return True
    return "/" not in entry and folded == basename


def _check_manifest(base, files):
    """D1-D5: a manifest describes only the files it names."""
    manifests = [path for path in files if _is_manifest(path)]
    if not manifests:
        return []

    groups = {}
    for manifest in manifests:
        scope, recursive = _manifest_scope(manifest)
        groups.setdefault((scope, recursive), []).append(manifest)

    failures = []
    for key in sorted(groups, key=lambda item: (item[0].as_posix(), item[1])):
        scoped = groups[key]
        scope, recursive = key
        described = [
            path
            for path in files
            if not _is_manifest(path) and _in_scope(path, scope, recursive)
        ]
        manifest_names = {manifest.name.casefold() for manifest in scoped}
        manifest_display = sorted(_display(base, manifest) for manifest in scoped)
        scope_display = _display_dir(base, scope)
        contents = {manifest: _read_manifest(manifest) for manifest in scoped}

        # D4: any manifest without a name column forces the row-count fallback.
        if any(_name_column(header) is None for header, _rows in contents.values()):
            rows = sum(
                _count_data_rows(records, manifest_names)
                for _header, records in contents.values()
            )
            if rows != len(described):
                failures.append(
                    {
                        "check": "manifest",
                        "message": (
                            f"manifest in {scope_display}: "
                            f"{rows} data row(s) for {len(described)} file(s)"
                        ),
                        "manifests": manifest_display,
                        "rows": rows,
                        "files": len(described),
                        "scope": scope_display,
                    }
                )
            continue

        # D3: union the named entries, then match them against the scope files.
        entries = set()
        for manifest in scoped:
            header, records = contents[manifest]
            index = _name_column(header)
            for record in records:
                if not any(cell.strip() for cell in record):
                    continue
                raw = record[index].strip() if index < len(record) else ""
                if not raw:
                    continue
                entry = raw.replace("\\", "/")
                while entry.startswith("./"):
                    entry = entry[2:]
                if Path(entry).name.casefold() in manifest_names:
                    continue
                entries.add(entry)

        manifest_folder = scoped[0].parent
        candidates = [
            (
                path,
                path.relative_to(scope).as_posix().casefold(),
                path.relative_to(manifest_folder).as_posix().casefold(),
                path.name.casefold(),
            )
            for path in described
        ]

        def _file_matched(candidate):
            path, scope_rel, manifest_rel, basename = candidate
            return any(
                _entry_matches(entry, scope_rel, manifest_rel, basename)
                for entry in entries
            )

        def _entry_matched(entry):
            return any(
                _entry_matches(entry, scope_rel, manifest_rel, basename)
                for _path, scope_rel, manifest_rel, basename in candidates
            )

        missing = sorted(entry for entry in entries if not _entry_matched(entry))
        unlisted = sorted(
            _display(base, candidate[0])
            for candidate in candidates
            if not _file_matched(candidate)
        )
        if missing or unlisted:
            failures.append(
                {
                    "check": "manifest",
                    "message": (
                        f"manifest {', '.join(manifest_display)}: "
                        f"{len(missing)} missing, {len(unlisted)} unlisted "
                        f"in {scope_display}"
                    ),
                    "manifests": manifest_display,
                    "scope": scope_display,
                    "missing": missing,
                    "unlisted": unlisted,
                }
            )
    return failures


def _check_size(base, size_limit):
    """D11: reuse payload.check_bundle_size."""
    try:
        check_bundle_size(base, limit=size_limit)
    except PayloadTooLargeError as exc:
        return [
            {
                "check": "size",
                "message": str(exc),
                "size": exc.size,
                "limit": exc.limit,
            }
        ]
    return []


def _iter_lines(path):
    """Yield ``(line_number, text)`` for a data file; skip binary ones (D6)."""
    name = path.name.casefold()
    if name.endswith(".gz"):
        try:
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
                yield from enumerate(fh, 1)
        except (OSError, EOFError):
            return
        return

    try:
        with path.open("rb") as fh:
            head = fh.read(8192)
    except OSError:
        return

    is_sqlite = name.endswith((".db", ".sqlite"))
    if b"\x00" in head and not is_sqlite:
        return
    if is_sqlite:
        try:
            raw = path.read_bytes()
        except OSError:
            return
        for number, chunk in enumerate(raw.split(b"\n"), 1):
            yield number, chunk.decode("utf-8", errors="replace")
        return

    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            yield from enumerate(fh, 1)
    except OSError:
        return


def _secret_kinds(line):
    for match in _SECRET_RE.finditer(line):
        yield _SECRET_KINDS[match.lastgroup]


def _private_key_body_has_base64(text):
    """D6: whether at least 64 base64 chars follow a header across the text."""
    count = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\":
            follow = text[index + 1] if index + 1 < length else ""
            if follow in ("n", "r", "\\"):
                index += 2
                continue
            return False
        if char.isspace():
            index += 1
            continue
        if char in _BASE64_CHARS:
            count += 1
            if count >= _PRIVATE_KEY_BODY_MIN:
                return True
            index += 1
            continue
        return False
    return False


def _record_failure(display, number, kind, seen, failures):
    key = (display, number, kind)
    if key in seen:
        return
    seen.add(key)
    failures.append(
        {
            "check": "secrets",
            "message": f"possible {kind} at {display} line {number}",
            "file": display,
            "line": number,
            "kind": kind,
        }
    )


def _scan_lines(lines, display, seen, failures):
    buffered = list(lines)
    for number, line in buffered:
        for kind in _secret_kinds(line):
            _record_failure(display, number, kind, seen, failures)
    for index, (number, line) in enumerate(buffered):
        match = _PRIVATE_KEY_HEADER_RE.search(line)
        if match is None:
            continue
        body = (
            line[match.end() :]
            + "\n"
            + "".join(text for _number, text in buffered[index + 1 :])
        )
        if _private_key_body_has_base64(body):
            _record_failure(display, number, "private-key", seen, failures)


def _check_secrets(base, files, prompt):
    """D6: scan every data file and the prompt; never report the match."""
    failures = []
    seen = set()
    for path in files:
        _scan_lines(_iter_lines(path), _display(base, path), seen, failures)
    if prompt:
        _scan_lines(enumerate(str(prompt).splitlines(), 1), "prompt", seen, failures)
    return failures


def _check_outputs_named(prompt, expected_outputs):
    """D7: each expected output name appears verbatim in the prompt."""
    text = prompt or ""
    missing = sorted({name for name in expected_outputs if name not in text})
    if not missing:
        return []
    return [
        {
            "check": "outputs-named",
            "message": (
                "prompt does not name expected output(s): " + ", ".join(missing)
            ),
            "missing": missing,
        }
    ]
