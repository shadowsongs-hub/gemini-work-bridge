"""Slim Google layer tests: authorized_user credentials and the Drive/Gmail API."""

import json
from datetime import UTC, datetime

import pytest
from fakes import DUMMY_USER_INFO, FakeDriveService, http_error
from google.oauth2.credentials import Credentials
from googleapiclient.errors import HttpError

from gemini_work_bridge.google_api.credentials import load_credentials
from gemini_work_bridge.google_api.drive import DriveApi

SERVICE_ACCOUNT_INFO = {
    "type": "service_account",
    "project_id": "dummy-project",
    "private_key_id": "dummy-key-id",
    "private_key": (
        "-----BEGIN PRIVATE KEY-----\nMIIsecretprivatekeymaterial\n"
        "-----END PRIVATE KEY-----\n"
    ),
    "client_email": "svc@dummy-project.iam.gserviceaccount.com",
    "token_uri": "https://oauth2.googleapis.com/token",
}


def test_load_credentials_authorized_user():
    creds = load_credentials(info=dict(DUMMY_USER_INFO))

    assert isinstance(creds, Credentials)
    assert creds.refresh_token == "dummy-refresh-token"
    assert creds.token_uri == "https://oauth2.googleapis.com/token"


def test_load_credentials_missing_refresh_token():
    missing = dict(DUMMY_USER_INFO)
    del missing["refresh_token"]

    with pytest.raises(ValueError) as exc_info:
        load_credentials(info=missing)

    assert "refresh_token" in str(exc_info.value)
    assert "dummy-client-secret" not in str(exc_info.value)


@pytest.mark.parametrize("source", ["info", "path"])
def test_load_credentials_rejects_service_account(tmp_path, source):
    info = dict(SERVICE_ACCOUNT_INFO)
    if source == "info":
        call = {"info": info}
    else:
        creds_path = tmp_path / "sa.json"
        creds_path.write_text(json.dumps(info))
        call = {"path": str(creds_path)}

    with pytest.raises(ValueError) as exc_info:
        load_credentials(**call)

    message = str(exc_info.value)
    assert "authorized_user" in message
    assert "BEGIN PRIVATE KEY" not in message
    assert "MIIsecretprivatekeymaterial" not in message


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"path": "/tmp/creds.json", "info": dict(DUMMY_USER_INFO)},
    ],
)
def test_load_credentials_requires_exactly_one_source(kwargs):
    with pytest.raises(ValueError):
        load_credentials(**kwargs)


def test_drive_api_write_calls(tmp_path):
    service = FakeDriveService()
    api = DriveApi(service)
    parent_id = api.create_folder("parent", "root")

    live_id = service.add_file("o'brien", parent_id, b"live")
    service.add_file("o'brien", parent_id, b"trashed", trashed=True)
    found = api.find_children(parent_id, name="o'brien")
    assert [f.id for f in found] == [live_id]

    local = tmp_path / "upload.txt"
    local.write_bytes(b"v1")
    first_id = api.upload_file(str(local), "upload.txt", parent_id)
    local.write_bytes(b"v2")
    again_id = api.upload_file(str(local), "upload.txt", parent_id, file_id=first_id)
    assert again_id == first_id
    assert api.download_bytes(first_id) == b"v2"
    new_id = api.upload_file(str(local), "other.txt", parent_id)
    assert new_id != first_id

    doc_id = service.add_file(
        "doc.md", parent_id, b"# hi", mime_type="application/vnd.google-apps.document"
    )
    assert api.export_bytes(doc_id, "text/markdown") == b"# hi"
    assert service.exports[-1] == (doc_id, "text/markdown")

    service.get_error = http_error("get boom")
    with pytest.raises(HttpError):
        api.get(first_id)


def test_drive_api_reads_modified_time():
    """modified_time is Drive's modifiedTime, or created_time when Drive sends none."""
    service = FakeDriveService()
    api = DriveApi(service)
    parent_id = api.create_folder("parent", "root")
    modified = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)

    dated_id = service.add_file("result.json", parent_id, modified=modified)
    bare_id = service.add_file("status.json", parent_id)
    del service.items[bare_id]["modifiedTime"]

    found = {item.id: item for item in api.find_children(parent_id)}
    assert found[dated_id].modified_time == modified
    assert found[bare_id].modified_time == found[bare_id].created_time
