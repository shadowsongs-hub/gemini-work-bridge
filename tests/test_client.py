"""GeminiBridgeClient tests: submit staging, poll, status, fetch, gc."""

import json
import shlex
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from fakes import FakeDriveService, FakeGmailService, drive_client, result_text

from gemini_work_bridge.client import GeminiBridgeClient
from gemini_work_bridge.config import BridgeConfig
from gemini_work_bridge.contract import JobSpec
from gemini_work_bridge.errors import (
    BridgeTransportError,
    ContractError,
    DriveAmbiguityError,
    GeminiBridgeError,
    JobNotFoundError,
    MissingOutputError,
    PayloadTooLargeError,
)
from gemini_work_bridge.google_api.gmail import GmailApi
from gemini_work_bridge.transport import SshTransport
from gemini_work_bridge.wake import GmailWake

PAGE_SPEC = {
    "schema_version": "1.0",
    "job_id": "20261213-retro-0042",
    "task_type": "transcript_retro",
    "prompt": "...",
    "inputs": [{"path": "data/runs.db", "description": "..."}],
    "expected_outputs": [{"name": "report.md", "format": "markdown"}],
    "timeout_minutes": 15,
}

PAGE_RESULT = {
    "schema_version": "1.0",
    "job_id": "20261213-retro-0042",
    "status": "ok",
    "summary": "...",
    "metrics": {"runs_analyzed": 42},
    "artifacts": [
        {
            "name": "report.md",
            "path": "outbox/20261213-retro-0042/report.md",
        }
    ],
    "error": None,
}

ROOT = "gemini-bridge"
JOB = PAGE_SPEC["job_id"]
STATUS_PATH = f"{ROOT}/outbox/{JOB}/status.json"


def _status_text(**overrides):
    payload = {
        "schema_version": "1.0",
        "job_id": JOB,
        "state": "running",
        "started_at": "2026-12-13T10:00:00Z",
        "worker": "scheduled-task-1",
    }
    payload.update(overrides)
    return json.dumps(payload)


def _completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


class FakeTransport:
    """Records mutating operations; serves canned text per path or for all."""

    def __init__(self, result_text=None, existing=None, texts=None, ambiguous=()):
        self.result_text = result_text
        self.texts = dict(texts or {})
        self.existing = set(existing or ())
        self.ambiguous = set(ambiguous)
        self.log = []
        self.reads = []
        self.exists_calls = []

    def mkdir_p(self, path):
        self.log.append(("mkdir_p", path))

    def push(self, local, remote):
        self.log.append(("push", local, remote))

    def move(self, src, dst):
        self.log.append(("move", src, dst))

    def pull(self, remote, local):
        self.log.append(("pull", remote, local))

    def remove_tree(self, path):
        self.log.append(("remove_tree", path))

    def read_text(self, path):
        self.reads.append(path)
        if path in self.ambiguous:
            raise DriveAmbiguityError(
                path, path.rsplit("/", 1)[-1], "parent", ["a", "b"]
            )
        return self.texts.get(path, self.result_text)

    def exists(self, path):
        self.exists_calls.append(path)
        return path in self.existing

    def run(self, remote_cmd):
        self.log.append(("run", tuple(remote_cmd)))
        return _completed(0)

    def gc(self, root, older_than_days):
        self.log.append(("gc", root, older_than_days))


def _client_and_transport(result_text=None, smtp=None, existing=None, **kwargs):
    transport = FakeTransport(result_text=result_text, existing=existing, **kwargs)
    client = GeminiBridgeClient(
        BridgeConfig(host="h", user="u"), transport=transport, smtp=smtp
    )
    return client, transport


@pytest.fixture()
def staged_spec_and_data(tmp_path):
    data_dir = tmp_path / "data_src"
    data_dir.mkdir()
    (data_dir / "runs.db").write_bytes(b"db")
    spec = JobSpec(
        job_id=JOB,
        task_type=PAGE_SPEC["task_type"],
        prompt=PAGE_SPEC["prompt"],
        inputs=[{"path": "data/runs.db", "description": "..."}],
        expected_outputs=PAGE_SPEC["expected_outputs"],
        timeout_minutes=15,
    )
    return spec, data_dir


def test_client_submit_stages_data_then_spec_last(staged_spec_and_data):
    spec, data_dir = staged_spec_and_data
    client, transport = _client_and_transport()

    assert client.submit(spec, data_dir) == "staged"

    assert transport.log[0] == ("mkdir_p", f"{ROOT}/inbox/{JOB}/data")
    # The outbox folder is created after the data push, before spec.json.
    assert [entry[0] for entry in transport.log] == [
        "mkdir_p",
        "push",
        "mkdir_p",
        "push",
        "move",
    ]
    assert transport.log[1][2] == f"{ROOT}/inbox/{JOB}/data/"
    assert transport.log[2] == ("mkdir_p", f"{ROOT}/outbox/{JOB}")
    assert transport.log[3][2] == f"{ROOT}/inbox/{JOB}/.spec.json.tmp"
    assert transport.log[4] == (
        "move",
        f"{ROOT}/inbox/{JOB}/.spec.json.tmp",
        f"{ROOT}/inbox/{JOB}/spec.json",
    )
    # the local temp file holding the spec is cleaned up after the move
    assert not Path(transport.log[3][1]).exists()


def test_client_submit_skips_already_done(staged_spec_and_data):
    spec, data_dir = staged_spec_and_data
    client, transport = _client_and_transport(result_text=json.dumps(PAGE_RESULT))

    assert client.submit(spec, data_dir) == "already_done"
    assert all(entry[0] != "push" for entry in transport.log)


@pytest.mark.parametrize("kind", ["missing_input", "too_large"])
def test_client_submit_validates_before_any_push(
    staged_spec_and_data, kind, monkeypatch
):
    spec, data_dir = staged_spec_and_data
    client, transport = _client_and_transport()

    if kind == "missing_input":
        spec.inputs[0].path = "data/absent.db"
        with pytest.raises(ContractError):
            client.submit(spec, data_dir)
    else:

        def _too_large(path, limit=None):
            raise PayloadTooLargeError(
                "bundle 999999999 >= limit 100", size=999999999, limit=100
            )

        monkeypatch.setattr(
            "gemini_work_bridge.client.check_bundle_size",
            _too_large,
        )
        with pytest.raises(PayloadTooLargeError):
            client.submit(spec, data_dir)

    assert all(entry[0] != "push" for entry in transport.log)


@pytest.mark.parametrize(
    "result_text,expected_status",
    [(None, None), (json.dumps(PAGE_RESULT), "ok")],
)
def test_client_poll_missing_and_present(result_text, expected_status):
    client, _transport = _client_and_transport(result_text=result_text)

    result = client.poll(JOB)

    if expected_status is None:
        assert result is None
    else:
        assert result is not None and result.status == expected_status


def test_client_poll_invalid_raises_contract():
    client, _transport = _client_and_transport(result_text="{bad json")

    with pytest.raises(ContractError):
        client.poll(JOB)


@pytest.mark.parametrize(
    "kind,expected_state",
    [
        ("result_ok", "ok"),
        ("result_error", "error"),
        ("status_json", "running"),
        ("status_bad", "running"),
        ("status_ambiguous", "running"),
        ("queued", "queued"),
        ("outbox_only", "not_found"),
        ("nothing", "not_found"),
        ("result_invalid", None),
    ],
)
def test_client_status_states(kind, expected_state):
    kwargs = {}
    existing = set()
    if kind == "result_ok":
        kwargs["result_text"] = json.dumps(PAGE_RESULT)
    elif kind == "result_error":
        kwargs["result_text"] = json.dumps(
            dict(PAGE_RESULT, status="error", error="boom")
        )
    elif kind == "result_invalid":
        kwargs["result_text"] = "{bad json"
    elif kind == "status_json":
        kwargs["texts"] = {STATUS_PATH: _status_text()}
    elif kind == "status_bad":
        kwargs["texts"] = {STATUS_PATH: "{bad json"}
    elif kind == "status_ambiguous":
        kwargs["ambiguous"] = {STATUS_PATH}
    elif kind == "queued":
        existing.add(f"{ROOT}/inbox/{JOB}/spec.json")
    elif kind == "outbox_only":
        existing.add(f"{ROOT}/outbox/{JOB}")
    client, _transport = _client_and_transport(existing=existing, **kwargs)

    if expected_state is None:
        with pytest.raises(ContractError):
            client.status(JOB)
        return

    job_status = client.status(JOB)

    assert job_status.state == expected_state
    if expected_state in ("ok", "error"):
        assert job_status.result is not None
        assert job_status.result.status == expected_state
        assert job_status.finished is True
    else:
        assert job_status.result is None
        assert job_status.finished is False
    if kind == "status_json":
        assert job_status.started_at is not None
        assert job_status.updated_at is None
        assert job_status.worker == "scheduled-task-1"
        assert job_status.age_seconds is not None and job_status.age_seconds >= 0
    if kind in ("status_bad", "status_ambiguous", "queued") or (
        expected_state == "not_found"
    ):
        assert job_status.started_at is None
        assert job_status.age_seconds is None


def test_client_fetch_missing_job_raises_job_not_found(tmp_path):
    client, _transport = _client_and_transport()

    with pytest.raises(JobNotFoundError) as exc_info:
        client.fetch(JOB, tmp_path / "out")

    assert isinstance(exc_info.value, ContractError)
    assert "not found" in str(exc_info.value)


@pytest.mark.parametrize("kind", ["not_found", "queued", "running", "ok"])
def test_client_fetch_missing_and_present(tmp_path, kind):
    kwargs = {}
    existing = set()
    if kind == "queued":
        existing.add(f"{ROOT}/inbox/{JOB}/spec.json")
    elif kind == "running":
        kwargs["texts"] = {STATUS_PATH: _status_text()}
    elif kind == "ok":
        kwargs["result_text"] = json.dumps(PAGE_RESULT)
    client, transport = _client_and_transport(existing=existing, **kwargs)

    if kind == "not_found":
        with pytest.raises(JobNotFoundError):
            client.fetch(JOB, tmp_path / "out")
    elif kind in ("queued", "running"):
        with pytest.raises(ContractError) as exc_info:
            client.fetch(JOB, tmp_path / "out")
        assert kind in str(exc_info.value)
        assert all(entry[0] != "pull" for entry in transport.log)
    else:
        result = client.fetch(JOB, tmp_path / "out")
        assert result.status == "ok"
        assert ("pull", f"{ROOT}/outbox/{JOB}/", transport.log[-1][2]) in [
            (e[0], e[1], e[2]) for e in transport.log if e[0] == "pull"
        ]


_FETCH_SPEC = {
    "schema_version": "1.0",
    "job_id": "job-1",
    "task_type": "t",
    "prompt": "p",
    "inputs": [],
    "expected_outputs": [
        {"name": "a.csv", "format": "csv"},
        {"name": "b.md", "format": "md"},
    ],
    "timeout_minutes": 15,
}


def _seed_outbox(service, *, status="ok", spec=True, outputs=(), doc_outputs=()):
    root = service.add_folder("gemini-bridge")
    inbox_job = service.add_folder("job-1", service.add_folder("inbox", root))
    outbox_job = service.add_folder("job-1", service.add_folder("outbox", root))
    if spec:
        service.add_file("spec.json", inbox_job, json.dumps(_FETCH_SPEC))
    service.add_file("result.json", outbox_job, result_text("job-1", status=status))
    for name, content in outputs:
        service.add_file(name, outbox_job, content)
    for name, content, mime_type in doc_outputs:
        service.add_file(name, outbox_job, content, mime_type=mime_type)
    return outbox_job


@pytest.mark.parametrize(
    "kind", ["missing", "all_present", "status_error", "no_spec", "doc_export"]
)
def test_client_fetch_checks_expected_outputs(tmp_path, kind):
    service = FakeDriveService()
    client, _transport = drive_client(service)
    doc = "application/vnd.google-apps.document"
    status = "error" if kind == "status_error" else "ok"
    kwargs = {"spec": kind != "no_spec", "status": status}
    if kind == "missing":
        kwargs["outputs"] = [("a.csv", "id\n1\n")]
    elif kind == "all_present":
        kwargs["outputs"] = [("a.csv", "id\n1\n"), ("b.md", "# hi")]
    elif kind == "status_error":
        # Missing b.md, but an error result produces no outputs: no raise.
        kwargs["outputs"] = [("a.csv", "id\n1\n")]
    elif kind == "doc_export":
        # A Google Doc named b.md is exported on pull and satisfies the check.
        kwargs["outputs"] = [("a.csv", "id\n1\n")]
        kwargs["doc_outputs"] = [("b.md", b"# hi", doc)]
    _seed_outbox(service, **kwargs)
    out = tmp_path / "out"

    if kind == "missing":
        with pytest.raises(MissingOutputError) as exc_info:
            client.fetch("job-1", out)
        assert exc_info.value.missing == ["b.md"]
        assert "b.md" in str(exc_info.value)
        return

    result = client.fetch("job-1", out)
    assert result.status == kwargs["status"]
    if kind == "all_present":
        assert (out / "b.md").read_bytes() == b"# hi"
    if kind == "doc_export":
        assert (out / "b.md").read_bytes() == b"# hi"


def test_client_fetch_missing_spec_check_skips_bad_json(tmp_path):
    service = FakeDriveService()
    client, _transport = drive_client(service)
    root = service.add_folder("gemini-bridge")
    inbox_job = service.add_folder("job-1", service.add_folder("inbox", root))
    outbox_job = service.add_folder("job-1", service.add_folder("outbox", root))
    service.add_file("spec.json", inbox_job, "{bad json")
    service.add_file("result.json", outbox_job, result_text("job-1", status="ok"))

    result = client.fetch("job-1", tmp_path / "out")

    assert result.status == "ok"


def test_client_gc_and_wake_without_smtp():
    client, transport = _client_and_transport()

    client.gc(14)
    assert transport.log[-1] == ("gc", ROOT, 14)

    # The ssh transport gc sends the exact find argv.
    ssh_client = GeminiBridgeClient(
        BridgeConfig(host="h", user="u"),
        transport=SshTransport(BridgeConfig(host="h", user="u")),
    )
    with patch(
        "gemini_work_bridge.transport.subprocess.run",
        return_value=_completed(0),
    ) as run:
        ssh_client.gc(14)
    expected = [
        "find",
        f"{ROOT}/inbox",
        f"{ROOT}/outbox",
        "-mindepth",
        "1",
        "-maxdepth",
        "1",
        "-type",
        "d",
        "-mtime",
        "+14",
        "-exec",
        "rm",
        "-rf",
        "{}",
        "+",
    ]
    assert run.call_args.args[0][-1] == shlex.join(expected)

    with pytest.raises(GeminiBridgeError):
        client.wake("job-1")


def test_client_cleanup_removes_both_folders():
    client, transport = _client_and_transport()

    client.cleanup("job-1")

    assert transport.log == [
        ("remove_tree", f"{ROOT}/inbox/job-1"),
        ("remove_tree", f"{ROOT}/outbox/job-1"),
    ]


def test_client_rewake_if_stale(staged_spec_and_data):
    """A queued job is re-woken once its last wake is stale, up to max_wakes."""
    spec, data_dir = staged_spec_and_data
    service = FakeDriveService()
    _client, transport = drive_client(service)
    gmail = FakeGmailService()
    client = GeminiBridgeClient(
        transport.config,
        transport=transport,
        waker=GmailWake(GmailApi(gmail), recipient="rcpt@example.com"),
    )
    client.submit(spec, data_dir)

    def age_last_wake(minutes):
        moments = client.wakes(JOB)
        moments[-1] -= timedelta(minutes=minutes)
        body = {"job_id": JOB, "wakes": [m.isoformat() for m in moments]}
        client._put_text(client._wake_log_path(JOB), json.dumps(body))

    # staged with no wake log (an older client, or --no-wake): re-woken at once
    _status, rewoken, count = client.rewake_if_stale(JOB, 10, 3)
    assert (rewoken, count, len(gmail.sent)) == (True, 1, 1)
    # the last wake is recent: no re-wake
    _status, rewoken, count = client.rewake_if_stale(JOB, 10, 3)
    assert (rewoken, count, len(gmail.sent)) == (False, 1, 1)
    # stale: re-woken until the log holds max_wakes wakes, then it stops
    for expected in (2, 3):
        age_last_wake(11)
        _status, rewoken, count = client.rewake_if_stale(JOB, 10, 3)
        assert (rewoken, count) == (True, expected)
    age_last_wake(11)
    _status, rewoken, count = client.rewake_if_stale(JOB, 10, 3)
    assert (rewoken, count, len(gmail.sent)) == (False, 3, 3)
    assert all(m["subject"] == f"[gemini-bridge] job:{JOB}" for m in gmail.sent)

    # a claimed (running) job is never re-woken, even with a stale log
    outbox = service.folder_id_at(f"gemini-bridge/outbox/{JOB}")
    service.add_file("status.json", outbox, _status_text())
    job_status, rewoken, count = client.rewake_if_stale(JOB, 10, 99)
    assert (job_status.state, rewoken, count) == ("running", False, None)
    assert datetime.now(UTC) - client.wakes(JOB)[-1] > timedelta(minutes=10)


def test_client_wake_survives_an_unreadable_wake_log(monkeypatch):
    """A wake that went out is not reported as failed when its log read fails."""
    service = FakeDriveService()
    _client, transport = drive_client(service)
    gmail = FakeGmailService()
    client = GeminiBridgeClient(
        transport.config,
        transport=transport,
        waker=GmailWake(GmailApi(gmail), recipient="rcpt@example.com"),
    )

    def broken(_job_id):
        raise BridgeTransportError("Drive read failed")

    monkeypatch.setattr(client, "_wake_log", broken)

    assert client.wake(JOB) is None
    assert len(gmail.sent) == 1


def test_client_wake_records_each_wake_recipient():
    """Every wake appends its recipient, index-aligned with its wake time."""
    service = FakeDriveService()
    _client, transport = drive_client(service)
    gmail = FakeGmailService()

    def waker_for(recipient):
        return GeminiBridgeClient(
            transport.config,
            transport=transport,
            waker=GmailWake(GmailApi(gmail), recipient=recipient),
        )

    transport.mkdir_p(f"{ROOT}/inbox/{JOB}")
    assert waker_for("w1@example.com").wake(JOB) == 1
    assert waker_for("w2@example.com").wake(JOB) == 2

    log = json.loads(transport.read_text(f"{ROOT}/inbox/{JOB}/wakes.json"))
    assert len(log["wakes"]) == 2
    assert log["recipients"] == ["w1@example.com", "w2@example.com"]


@pytest.mark.parametrize(
    "legacy_log",
    [
        # written before recipients were recorded
        {"job_id": JOB, "wakes": ["2026-12-16T09:00:00+00:00"]},
        # two recipients for one wake
        {
            "job_id": JOB,
            "wakes": ["2026-12-16T09:00:00+00:00"],
            "recipients": ["w1", "w2"],
        },
    ],
    ids=["no-recipients-key", "length-mismatch"],
)
def test_client_wake_log_without_aligned_recipients_still_reads(legacy_log):
    """Unaligned recipients read as unknown, the wakes still count, and a new wake
    rewrites the log aligned."""
    service = FakeDriveService()
    _client, transport = drive_client(service)
    gmail = FakeGmailService()
    client = GeminiBridgeClient(
        transport.config,
        transport=transport,
        waker=GmailWake(GmailApi(gmail), recipient="w1"),
    )
    transport.mkdir_p(f"{ROOT}/inbox/{JOB}")
    client._put_text(client._wake_log_path(JOB), json.dumps(legacy_log))

    assert client.wakes(JOB) == [datetime(2026, 12, 16, 9, 0, tzinfo=UTC)]
    assert client.wake(JOB) == 2

    log = json.loads(transport.read_text(f"{ROOT}/inbox/{JOB}/wakes.json"))
    assert len(log["wakes"]) == 2
    assert log["recipients"] == [None, "w1"]


WORKERS_NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def _ago(**delta):
    return WORKERS_NOW - timedelta(**delta)


def _status_at(moment):
    return _status_text(started_at=moment.isoformat(), updated_at=moment.isoformat())


def _workers_drive():
    service = FakeDriveService()
    root = service.add_folder(ROOT)
    return (
        service,
        service.add_folder("inbox", root),
        service.add_folder("outbox", root),
    )


def _add_job(
    service,
    inbox,
    outbox,
    job_id,
    *,
    wakes=(),
    legacy_log=False,
    status=None,
    status_modified=None,
    result_modified=None,
):
    """Seed one job's wake log (inbox) and outbox files. *wakes* holds (moment,
    alias) pairs; *legacy_log* writes the log without its recipients list."""
    if wakes:
        log = {"job_id": job_id, "wakes": [moment.isoformat() for moment, _ in wakes]}
        if not legacy_log:
            log["recipients"] = [alias for _, alias in wakes]
        service.add_file(
            "wakes.json", service.add_folder(job_id, inbox), json.dumps(log)
        )
    job_outbox = service.add_folder(job_id, outbox)
    if status is not None:
        service.add_file("status.json", job_outbox, status, modified=status_modified)
    if result_modified is not None:
        service.add_file(
            "result.json", job_outbox, result_text(job_id), modified=result_modified
        )


OCCUPANCY_CASES = [
    pytest.param(
        {
            "wakes": [(_ago(hours=1), "w1")],
            "status": _status_at(_ago(minutes=10)),
            "status_modified": _ago(minutes=5),
        },
        ("running", None, JOB, None, None),
        id="running",
    ),
    pytest.param(
        {"wakes": [(_ago(minutes=2), "w1")]},
        ("queued", None, JOB, None, None),
        id="queued",
    ),
    pytest.param(
        {"wakes": [(_ago(hours=1), "w1")], "result_modified": _ago(minutes=5)},
        ("cooling_down", 900, None, JOB, _ago(minutes=-15)),
        id="cooling-down",
    ),
    pytest.param(
        {"wakes": [(_ago(hours=1), "w1")], "result_modified": _ago(minutes=20)},
        ("idle", 0, None, JOB, WORKERS_NOW),
        id="idle-at-exactly-cooldown",
    ),
    pytest.param(
        {
            "wakes": [(_ago(hours=1), "w1")],
            "legacy_log": True,
            "status": _status_at(_ago(minutes=5)),
            "status_modified": _ago(minutes=5),
        },
        ("idle", 0, None, None, None),
        id="wake-log-without-recipients",
    ),
    pytest.param(
        {
            "wakes": [(_ago(hours=1), "w1")],
            "status": _status_at(_ago(hours=3)),
            "status_modified": _ago(hours=3),
        },
        ("idle", 0, None, None, None),
        id="stale-running-job",
    ),
]


@pytest.mark.parametrize(("job", "expected"), OCCUPANCY_CASES)
def test_workers_infers_state_from_drive(job, expected):
    service, inbox, outbox = _workers_drive()
    _add_job(service, inbox, outbox, JOB, **job)
    client, _transport = drive_client(service)

    (occupancy,) = client.workers(["w1"], now=WORKERS_NOW)

    observed = (
        occupancy.state,
        occupancy.cooldown_remaining_seconds,
        occupancy.active_job_id,
        occupancy.last_job_id,
        occupancy.ready_at,
    )
    assert observed == expected


def test_pick_worker_chooses_least_recently_used_idle():
    service, inbox, outbox = _workers_drive()
    _add_job(
        service,
        inbox,
        outbox,
        "old-w1",
        wakes=[(_ago(hours=3), "w1")],
        result_modified=_ago(hours=2),
    )
    _add_job(
        service,
        inbox,
        outbox,
        "mid-w2",
        wakes=[(_ago(hours=2), "w2")],
        result_modified=_ago(hours=1),
    )
    _add_job(
        service,
        inbox,
        outbox,
        "busy-w4",
        wakes=[(_ago(hours=1), "w4")],
        status=_status_at(_ago(minutes=5)),
        status_modified=_ago(minutes=5),
    )
    _add_job(service, inbox, outbox, "queued-w6", wakes=[(_ago(minutes=1), "w6")])
    _add_job(
        service,
        inbox,
        outbox,
        "cool-w7",
        wakes=[(_ago(hours=1), "w7")],
        result_modified=_ago(minutes=1),
    )
    client, _transport = drive_client(service)

    def pick(*aliases):
        return client.pick_worker(list(aliases), now=WORKERS_NOW)

    # never-seen w3 first; then the oldest finished worker, not list order
    assert pick("w1", "w2", "w3") == "w3"
    assert pick("w2", "w1") == "w1"
    # ties among never-seen workers keep the list order
    assert pick("w5", "w3") == "w5"
    assert pick("w3", "w5") == "w3"
    # every listed worker busy or cooling
    assert pick("w4") is None
    assert pick("w4", "w6", "w7") is None

    (never_seen,) = client.workers(["w3"], now=WORKERS_NOW)
    assert (never_seen.state, never_seen.cooldown_remaining_seconds) == ("idle", 0)
    assert never_seen.ready_at is None and never_seen.last_finished_at is None


def test_workers_lists_observed_aliases_and_rejects_bad_input():
    service, inbox, outbox = _workers_drive()
    _add_job(
        service,
        inbox,
        outbox,
        "stale-w3",
        wakes=[(_ago(hours=1), "w3")],
        status=_status_at(_ago(hours=3)),
        status_modified=_ago(hours=3),
    )
    _add_job(
        service,
        inbox,
        outbox,
        "done-w1",
        wakes=[(_ago(hours=1), "w1")],
        result_modified=_ago(hours=2),
    )
    client, _transport = drive_client(service)

    # no recipients given: every observed alias, sorted (a stale job still counts)
    assert [w.recipient for w in client.workers(now=WORKERS_NOW)] == ["w1", "w3"]
    # recipients given: only those aliases, in that order
    assert [w.recipient for w in client.workers(["w3"], now=WORKERS_NOW)] == ["w3"]

    with pytest.raises(ValueError):
        client.workers(["w1"], cooldown_minutes=-1, now=WORKERS_NOW)
    no_listing, _transport = _client_and_transport()
    with pytest.raises(GeminiBridgeError):
        no_listing.workers(["w1"])
