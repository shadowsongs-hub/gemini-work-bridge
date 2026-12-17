"""DriveTransport and build_drive_client tests on the in-memory fake service."""

import json
from datetime import UTC, datetime

import pytest
from fakes import (
    DUMMY_USER_INFO,
    FakeDriveService,
    drive_client,
    http_error,
    make_spec,
    result_text,
)
from google.auth.exceptions import RefreshError

from gemini_work_bridge.errors import BridgeTransportError, DriveAmbiguityError


def test_drive_submit_stages_and_read_text(tmp_path):
    service = FakeDriveService()
    client, transport = drive_client(service)
    data_dir = tmp_path / "data"
    (data_dir / "sub").mkdir(parents=True)
    (data_dir / "a.csv").write_text("id\n1\n")
    (data_dir / "sub" / "b.json").write_text("{}")

    assert client.submit(make_spec(), data_dir) == "staged"

    paths = service.paths()
    assert "gemini-bridge/inbox/job-1/data/a.csv" in paths
    assert "gemini-bridge/inbox/job-1/data/sub/b.json" in paths
    assert "gemini-bridge/inbox/job-1/spec.json" in paths
    assert "gemini-bridge/outbox/job-1" in paths
    assert not any(".spec.json.tmp" in p for p in paths)
    spec_on_drive = json.loads(service.data_at("gemini-bridge/inbox/job-1/spec.json"))
    assert spec_on_drive["job_id"] == "job-1"

    assert transport.read_text("gemini-bridge/inbox/missing/spec.json") is None
    assert transport.read_text("gemini-bridge/inbox/job-1/data/a.csv") == "id\n1\n"

    outbox_id = service.folder_id_at("gemini-bridge/outbox/job-1")
    service.add_file("result.json", outbox_id, result_text())
    assert client.submit(make_spec(), data_dir) == "already_done"


def test_drive_fetch_skips_google_native(tmp_path):
    service = FakeDriveService()
    client, _transport = drive_client(service)
    service.add_folder("gemini-bridge")
    outbox_root = service.add_folder("outbox", service.folder_id_at("gemini-bridge"))
    job_folder = service.add_folder("job-1", outbox_root)
    service.add_file("result.json", job_folder, result_text())
    service.add_file("summary.json", job_folder, "{}")
    nested = service.add_folder("nested", job_folder)
    service.add_file("x.csv", nested, "id\n1\n")
    # Slides and a Sheet not named *.csv have no text export form: still skipped.
    service.add_file(
        "deck", job_folder, b"", mime_type="application/vnd.google-apps.presentation"
    )
    service.add_file(
        "sheet", job_folder, b"", mime_type="application/vnd.google-apps.spreadsheet"
    )

    result = client.fetch("job-1", tmp_path / "out")

    assert result.status == "ok"
    assert (tmp_path / "out" / "result.json").is_file()
    assert (tmp_path / "out" / "summary.json").is_file()
    assert (tmp_path / "out" / "nested" / "x.csv").is_file()
    assert not (tmp_path / "out" / "deck").exists()
    assert not (tmp_path / "out" / "sheet").exists()
    assert service.exports == []


_DOC = "application/vnd.google-apps.document"
_SHEET = "application/vnd.google-apps.spreadsheet"


def test_drive_pull_exports_google_docs_and_sheets(tmp_path):
    service = FakeDriveService()
    client, _transport = drive_client(service)
    service.add_folder("gemini-bridge")
    outbox_root = service.add_folder("outbox", service.folder_id_at("gemini-bridge"))
    job_folder = service.add_folder("job-1", outbox_root)
    service.add_file("result.json", job_folder, result_text())
    doc_ids = {}
    for name, content in {
        "report.md": b"# report",
        "notes.txt": b"notes",
        "data.json": b"{}",
        "data.jsonl": b"{}\n",
        "data.csv": b"a,b\n1,2\n",
    }.items():
        doc_ids[name] = service.add_file(name, job_folder, content, mime_type=_DOC)
    sheet_id = service.add_file("table.csv", job_folder, b"a,b\n", mime_type=_SHEET)

    result = client.fetch("job-1", tmp_path / "out")

    assert result.status == "ok"
    out = tmp_path / "out"
    # The name is kept exactly; only the content is exported.
    assert (out / "report.md").read_bytes() == b"# report"
    assert (out / "notes.txt").read_bytes() == b"notes"
    assert (out / "data.json").read_bytes() == b"{}"
    assert (out / "data.jsonl").read_bytes() == b"{}\n"
    assert (out / "data.csv").read_bytes() == b"a,b\n1,2\n"
    assert (out / "table.csv").read_bytes() == b"a,b\n"
    exports = dict(service.exports)
    assert exports[doc_ids["report.md"]] == "text/markdown"
    for name in ("notes.txt", "data.json", "data.jsonl", "data.csv"):
        assert exports[doc_ids[name]] == "text/plain"
    assert exports[sheet_id] == "text/csv"


def test_drive_pull_export_error_becomes_transport_error(tmp_path):
    service = FakeDriveService()
    client, _transport = drive_client(service)
    service.add_folder("gemini-bridge")
    outbox_root = service.add_folder("outbox", service.folder_id_at("gemini-bridge"))
    job_folder = service.add_folder("job-1", outbox_root)
    service.add_file("result.json", job_folder, result_text())
    service.add_file("report.md", job_folder, b"# report", mime_type=_DOC)
    service.export_error = http_error("export boom")

    with pytest.raises(BridgeTransportError):
        client.fetch("job-1", tmp_path / "out")


def test_drive_push_uses_text_mime_types(tmp_path):
    service = FakeDriveService()
    _client, transport = drive_client(service)
    src = tmp_path / "src"
    src.mkdir()
    expected = {
        "a.jsonl": "text/plain",
        "b.json": "text/plain",
        "c.md": "text/markdown",
        "d.txt": "text/plain",
        "e.csv": "text/csv",
        "f.bin": "application/octet-stream",
    }
    for name in expected:
        (src / name).write_text("x")

    transport.push(str(src) + "/", "gemini-bridge/inbox/job-1/data/")

    folder = service.folder_id_at("gemini-bridge/inbox/job-1/data")
    mimes = {
        item["name"]: item["mimeType"]
        for item in service.items.values()
        if folder in item["parents"]
    }
    assert mimes == expected

    # The update-existing-file path keeps the text MIME too.
    (src / "c.md").write_text("y")
    transport.push(str(src) + "/", "gemini-bridge/inbox/job-1/data/")
    updated = [
        item
        for item in service.items.values()
        if item["name"] == "c.md" and folder in item["parents"]
    ]
    assert len(updated) == 1
    assert updated[0]["mimeType"] == "text/markdown"
    assert updated[0]["data"] == b"y"


def test_drive_ambiguity_raises_with_ids():
    service = FakeDriveService()
    _client, transport = drive_client(service)
    root_id = service.add_folder("gemini-bridge")
    inbox_a = service.add_folder("inbox", root_id)
    inbox_b = service.add_folder("inbox", root_id)

    with pytest.raises(DriveAmbiguityError) as exc_info:
        transport.mkdir_p("gemini-bridge/inbox/job-1")
    err = exc_info.value
    assert err.path == "gemini-bridge/inbox/job-1"
    assert err.name == "inbox"
    assert err.parent_id == root_id
    assert set(err.ids) == {inbox_a, inbox_b}
    assert not isinstance(err, BridgeTransportError)

    service2 = FakeDriveService()
    _c2, transport2 = drive_client(service2)
    root_a = service2.add_folder("gemini-bridge")
    root_b = service2.add_folder("gemini-bridge")
    with pytest.raises(DriveAmbiguityError) as exc2:
        transport2.mkdir_p("gemini-bridge/inbox/job-1")
    assert exc2.value.name == "gemini-bridge"
    assert exc2.value.parent_id == "root"
    assert set(exc2.value.ids) == {root_a, root_b}


def test_drive_path_and_config_guards():
    from gemini_work_bridge.drive import DriveConfig

    # root_folder_id pointing at a file
    service = FakeDriveService()
    file_id = service.add_file("not-a-folder", "root", b"x")
    _c, transport = drive_client(service, root_folder_id=file_id)
    with pytest.raises(BridgeTransportError):
        transport.mkdir_p("gemini-bridge/inbox/job-1")

    # root_folder_id pointing at a trashed folder
    service = FakeDriveService()
    trashed_id = service.add_folder("gemini-bridge", trashed=True)
    _c, transport = drive_client(service, root_folder_id=trashed_id)
    with pytest.raises(BridgeTransportError):
        transport.mkdir_p("gemini-bridge/inbox/job-1")

    # path whose first segment is not the remote root
    service = FakeDriveService()
    _c, transport = drive_client(service)
    with pytest.raises(BridgeTransportError):
        transport.read_text("other-root/inbox/job-1/spec.json")

    # remove_tree: missing path is a no-op; a shallow path refuses
    transport.remove_tree("gemini-bridge/inbox/ghost")
    service.add_folder("gemini-bridge")
    with pytest.raises(BridgeTransportError):
        transport.remove_tree("gemini-bridge/inbox")
    assert "gemini-bridge" in service.paths()

    # DriveConfig validation
    with pytest.raises(ValueError):
        DriveConfig()
    with pytest.raises(ValueError):
        DriveConfig(
            credentials_path="/tmp/creds.json",
            credentials_info=dict(DUMMY_USER_INFO),
        )
    with pytest.raises(ValueError):
        DriveConfig(credentials_info=dict(DUMMY_USER_INFO), root_folder_name="a/b")


def test_drive_move_replaces_destination():
    service = FakeDriveService()
    _client, transport = drive_client(service)
    transport.mkdir_p("gemini-bridge/inbox/job-1")
    src_id = service.add_file(
        "src.txt", service.folder_id_at("gemini-bridge/inbox/job-1"), b"new"
    )
    dst_id = service.add_file(
        "dst.txt", service.folder_id_at("gemini-bridge/inbox/job-1"), b"old"
    )

    transport.move(
        "gemini-bridge/inbox/job-1/src.txt", "gemini-bridge/inbox/job-1/dst.txt"
    )

    folder_id = service.folder_id_at("gemini-bridge/inbox/job-1")
    remaining = [
        item
        for item in service.items.values()
        if item["name"] == "dst.txt" and folder_id in item["parents"]
    ]
    assert [item["id"] for item in remaining] == [src_id]
    assert remaining[0]["data"] == b"new"
    assert dst_id not in service.items


def test_drive_failed_move_keeps_destination(monkeypatch):
    service = FakeDriveService()
    _client, transport = drive_client(service)
    transport.mkdir_p("gemini-bridge/inbox/job-1")
    folder = service.folder_id_at("gemini-bridge/inbox/job-1")
    service.add_file("src.txt", folder, b"new")
    dst_id = service.add_file("dst.txt", folder, b"old")

    def boom(*args, **kwargs):
        raise http_error("boom")

    monkeypatch.setattr(transport._api, "move", boom)
    with pytest.raises(BridgeTransportError):
        transport.move(
            "gemini-bridge/inbox/job-1/src.txt", "gemini-bridge/inbox/job-1/dst.txt"
        )
    assert service.items[dst_id]["data"] == b"old"


def test_drive_gc_deletes_only_old_job_folders():
    service = FakeDriveService()
    client, _transport = drive_client(service)
    root_id = service.add_folder("gemini-bridge")
    inbox_id = service.add_folder("inbox", root_id)
    outbox_id = service.add_folder("outbox", root_id)
    service.add_folder("old-in", inbox_id, days_ago=15)
    service.add_folder("new-in", inbox_id, days_ago=1)
    service.add_folder("old-out", outbox_id, days_ago=15)
    service.add_folder("new-out", outbox_id, days_ago=1)

    client.gc(14)

    paths = service.paths()
    assert "gemini-bridge/inbox/old-in" not in paths
    assert "gemini-bridge/outbox/old-out" not in paths
    assert "gemini-bridge/inbox/new-in" in paths
    assert "gemini-bridge/outbox/new-out" in paths

    # a second case with no outbox at all: gc must not fail
    service2 = FakeDriveService()
    client2, _t2 = drive_client(service2)
    root2 = service2.add_folder("gemini-bridge")
    inbox2 = service2.add_folder("inbox", root2)
    service2.add_folder("old", inbox2, days_ago=15)
    client2.gc(14)
    assert "gemini-bridge/inbox/old" not in service2.paths()


@pytest.mark.parametrize("kind", ["http", "refresh"])
def test_drive_google_errors_become_transport_errors(kind):
    service = FakeDriveService()
    _client, transport = drive_client(service)
    transport.mkdir_p("gemini-bridge/inbox/job-1")
    service.add_file(
        "spec.json", service.folder_id_at("gemini-bridge/inbox/job-1"), "{}"
    )
    if kind == "http":
        service.get_media_error = http_error("boom")
    else:
        service.list_error = RefreshError("token revoked")
    with pytest.raises(BridgeTransportError):
        transport.read_text("gemini-bridge/inbox/job-1/spec.json")


def test_drive_transport_exists():
    service = FakeDriveService()
    _client, transport = drive_client(service)
    transport.mkdir_p("gemini-bridge/inbox/job-1")
    service.add_file(
        "spec.json", service.folder_id_at("gemini-bridge/inbox/job-1"), "{}"
    )

    assert transport.exists("gemini-bridge/inbox/job-1/spec.json") is True
    assert transport.exists("gemini-bridge/outbox/job-1") is False
    assert transport.exists("gemini-bridge/inbox/missing/spec.json") is False

    # a duplicate name under one folder is ambiguous, not a plain miss
    service2 = FakeDriveService()
    _c2, transport2 = drive_client(service2)
    root_id = service2.add_folder("gemini-bridge")
    inbox_id = service2.add_folder("inbox", root_id)
    service2.add_folder("job-1", inbox_id)
    service2.add_folder("job-1", inbox_id)
    with pytest.raises(DriveAmbiguityError):
        transport2.exists("gemini-bridge/inbox/job-1")


def test_build_drive_client_wake_requires_recipient(monkeypatch, drive_service):
    from gemini_work_bridge import drive as drive_module
    from gemini_work_bridge.drive import DriveApi, DriveConfig, DriveTransport

    config = DriveConfig(credentials_info=dict(DUMMY_USER_INFO))
    with pytest.raises(ValueError, match="recipient"):
        drive_module.build_drive_client(config, wake=True)

    monkeypatch.setattr(
        drive_module.DriveApi,
        "from_credentials",
        classmethod(lambda cls, credentials: DriveApi(drive_service)),
    )
    client = drive_module.build_drive_client(config, wake=False)
    assert client.waker is None
    assert isinstance(client.transport, DriveTransport)


def test_drive_list_dir_lists_children_and_missing_folder_is_empty():
    service = FakeDriveService()
    _client, transport = drive_client(service)
    root_id = service.add_folder("gemini-bridge")
    outbox_id = service.add_folder("outbox", root_id)
    finished = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
    service.add_folder("job-a", outbox_id, modified=finished)
    service.add_folder("job-b", outbox_id)

    listed = {item.name: item for item in transport.list_dir("gemini-bridge/outbox")}
    assert set(listed) == {"job-a", "job-b"}
    assert listed["job-a"].modified_time == finished

    assert transport.list_dir("gemini-bridge/no-such-folder") == []
