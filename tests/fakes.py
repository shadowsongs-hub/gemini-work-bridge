"""In-memory Drive and Gmail fakes for unit tests.

The fake Drive service implements ``files().list/get/create/update/delete/
get_media/export_media`` with ``.execute()``; the fake Gmail service implements
``users().messages().send``. No network.
"""

import base64
import json
import re
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from pathlib import Path
from types import SimpleNamespace

from googleapiclient.errors import HttpError

DUMMY_USER_INFO = {
    "type": "authorized_user",
    "client_id": "dummy-client-id",
    "client_secret": "dummy-client-secret",
    "refresh_token": "dummy-refresh-token",
}

_FOLDER = "application/vnd.google-apps.folder"


def http_error(message="fake http failure"):
    resp = SimpleNamespace(status=404, reason="Not Found")
    return HttpError(resp, message.encode())


def _unescape_query_value(raw):
    out = []
    i = 0
    while i < len(raw):
        if raw[i] == "\\" and i + 1 < len(raw):
            out.append(raw[i + 1])
            i += 2
        else:
            out.append(raw[i])
            i += 1
    return "".join(out)


class _FakeRequest:
    def __init__(self, result=None, error=None):
        self._result = result if result is not None else {}
        self._error = error

    def execute(self):
        if self._error is not None:
            raise self._error
        return self._result


class _FakeResponse(dict):
    def __init__(self, status, headers):
        super().__init__(headers)
        self.status = status
        self.reason = "OK"


class _FakeHttp:
    def __init__(self, service):
        self._service = service

    def request(self, uri, method="GET", headers=None, **kwargs):
        file_id = uri.rsplit("/", 1)[-1]
        data = self._service.items[file_id]["data"]
        range_header = (headers or {}).get("range", "")
        match = re.match(r"bytes=(\d+)-(\d+)", range_header)
        start = int(match.group(1)) if match else 0
        chunk = data[start:]
        end = start + len(chunk) - 1
        resp = _FakeResponse(
            206 if chunk else 200,
            {
                "content-range": f"bytes {start}-{max(end, start)}/{len(data)}",
                "content-length": str(len(chunk)),
            },
        )
        return resp, chunk


class _FakeMediaRequest:
    def __init__(self, service, file_id):
        self.uri = f"fake://media/{file_id}"
        self.headers = {}
        self.http = _FakeHttp(service)


def _media_mime(media_body):
    """Return the MIME type a ``MediaFileUpload`` was built with, if any."""
    if media_body is None:
        return None
    mimetype = getattr(media_body, "mimetype", None)
    if callable(mimetype):
        try:
            return mimetype()
        except Exception:
            return None
    return mimetype


def _read_media(media_body):
    if media_body is None:
        return b""
    if isinstance(media_body, bytes | bytearray):
        return bytes(media_body)
    filename = getattr(media_body, "_filename", None)
    if filename:
        return Path(filename).read_bytes()
    stream = getattr(media_body, "_fd", None) or getattr(media_body, "stream", None)
    if stream is not None:
        try:
            stream.seek(0)
        except Exception:
            pass
        data = stream.read()
        return data.encode() if isinstance(data, str) else data
    return b""


class _FakeFiles:
    def __init__(self, service):
        self._service = service

    def list(self, q=None, fields=None, pageToken=None, **kwargs):
        svc = self._service
        if svc.list_error is not None:
            return _FakeRequest(error=svc.list_error)
        parent_match = re.search(r"'([^']*)' in parents", q or "")
        parent_id = parent_match.group(1) if parent_match else None
        name = None
        name_match = re.search(r"name = '((?:\\.|[^'\\])*)'", q or "")
        if name_match:
            name = _unescape_query_value(name_match.group(1))
        folders_only = f"mimeType = '{_FOLDER}'" in (q or "")
        files_only = f"mimeType != '{_FOLDER}'" in (q or "")
        trashed_filtered = "trashed = false" in (q or "")
        files = []
        for item in svc.items.values():
            if parent_id is not None and parent_id not in item["parents"]:
                continue
            if trashed_filtered and item["trashed"]:
                continue
            if name is not None and item["name"] != name:
                continue
            if folders_only and item["mimeType"] != _FOLDER:
                continue
            if files_only and item["mimeType"] == _FOLDER:
                continue
            files.append(svc._public(item))
        return _FakeRequest({"files": files})

    def get(self, fileId=None, fields=None, **kwargs):
        svc = self._service
        if svc.get_error is not None:
            return _FakeRequest(error=svc.get_error)
        item = svc.items.get(fileId)
        if item is None:
            return _FakeRequest(error=http_error("not found"))
        return _FakeRequest(svc._public(item))

    def create(self, body=None, media_body=None, fields=None, **kwargs):
        svc = self._service
        body = body or {}
        data = _read_media(media_body)
        item = svc._add(
            name=body.get("name", ""),
            parents=list(body.get("parents", [])),
            mime_type=body.get("mimeType") or "application/octet-stream",
            data=data,
        )
        return _FakeRequest({"id": item["id"], "name": item["name"]})

    def update(
        self,
        fileId=None,
        body=None,
        media_body=None,
        addParents=None,
        removeParents=None,
        **kwargs,
    ):
        # Drive v3 has only ``update`` (no ``patch``): it also moves files.
        svc = self._service
        item = svc.items[fileId]
        if media_body is not None:
            item["data"] = _read_media(media_body)
            media_mime = _media_mime(media_body)
            if media_mime:
                item["mimeType"] = media_mime
        if body and body.get("name"):
            item["name"] = body["name"]
        if removeParents:
            remove = {p for p in removeParents.split(",") if p}
            item["parents"] = [p for p in item["parents"] if p not in remove]
        if addParents:
            for parent in addParents.split(","):
                if parent and parent not in item["parents"]:
                    item["parents"].append(parent)
        return _FakeRequest(svc._public(item))

    def delete(self, fileId=None, **kwargs):
        self._service._delete_recursive(fileId)
        return _FakeRequest({})

    def get_media(self, fileId=None, **kwargs):
        svc = self._service
        if svc.get_media_error is not None:
            raise svc.get_media_error
        if fileId not in svc.items:
            raise http_error("not found")
        return _FakeMediaRequest(svc, fileId)

    def export_media(self, fileId=None, mimeType=None, **kwargs):
        svc = self._service
        if svc.export_error is not None:
            raise svc.export_error
        if fileId not in svc.items:
            raise http_error("not found")
        svc.exports.append((fileId, mimeType))
        return _FakeMediaRequest(svc, fileId)


class FakeDriveService:
    def __init__(self):
        self.items = {}
        self._counter = 0
        self.list_error = None
        self.get_error = None
        self.get_media_error = None
        self.export_error = None
        self.exports = []  # (file_id, mime_type) recorded from export_media

    def files(self):
        return _FakeFiles(self)

    def _add(
        self,
        name,
        parents,
        mime_type,
        data=b"",
        created=None,
        trashed=False,
        modified=None,
    ):
        self._counter += 1
        created = created or datetime.now(UTC)
        modified = modified or created
        item = {
            "id": f"id-{self._counter}",
            "name": name,
            "mimeType": mime_type,
            "parents": list(parents),
            "trashed": trashed,
            "createdTime": created.isoformat(),
            "modifiedTime": modified.isoformat(),
            "webViewLink": "",
            "size": len(data) if mime_type != _FOLDER else None,
            "data": data,
        }
        self.items[item["id"]] = item
        return item

    def _public(self, item):
        return {k: v for k, v in item.items() if k != "data"}

    def _delete_recursive(self, file_id):
        if file_id not in self.items:
            return
        children = [
            item["id"]
            for item in list(self.items.values())
            if file_id in item["parents"]
        ]
        for child_id in children:
            self._delete_recursive(child_id)
        del self.items[file_id]

    # seeding / assertion helpers
    def add_folder(
        self, name, parent_id="root", days_ago=0, trashed=False, modified=None
    ):
        created = datetime.now(UTC) - timedelta(days=days_ago)
        item = self._add(
            name,
            [parent_id],
            _FOLDER,
            created=created,
            trashed=trashed,
            modified=modified,
        )
        return item["id"]

    def add_file(
        self,
        name,
        parent_id,
        data=b"",
        mime_type="text/plain",
        days_ago=0,
        trashed=False,
        modified=None,
    ):
        if isinstance(data, str):
            data = data.encode()
        created = datetime.now(UTC) - timedelta(days=days_ago)
        item = self._add(
            name,
            [parent_id],
            mime_type,
            data=data,
            created=created,
            trashed=trashed,
            modified=modified,
        )
        return item["id"]

    def folder_id_at(self, path):
        segments = path.strip("/").split("/")
        parent_id = "root"
        found = None
        for segment in segments:
            matches = [
                item
                for item in self.items.values()
                if segment in [item["name"]]
                and parent_id in item["parents"]
                and not item["trashed"]
            ]
            assert len(matches) == 1, f"expected one {segment!r} under {parent_id}"
            found = matches[0]["id"]
            parent_id = found
        return found

    def paths(self):
        out = []

        def walk(parent_id, prefix):
            for item in list(self.items.values()):
                if parent_id in item["parents"] and not item["trashed"]:
                    path = f"{prefix}/{item['name']}" if prefix else item["name"]
                    out.append(path)
                    if item["mimeType"] == _FOLDER:
                        walk(item["id"], path)

        walk("root", "")
        return sorted(out)

    def data_at(self, path):
        parent_path, _, name = path.rpartition("/")
        parent_id = self.folder_id_at(parent_path) if parent_path else "root"
        for item in self.items.values():
            if item["name"] == name and parent_id in item["parents"]:
                return item["data"]
        raise AssertionError(f"no file at {path}")


class _FakeMessages:
    def __init__(self, service):
        self._service = service

    def send(self, userId=None, body=None, **kwargs):
        svc = self._service
        if svc.error is not None:
            return _FakeRequest(error=svc.error)
        raw = (body or {}).get("raw", "")
        decoded = base64.urlsafe_b64decode(raw.encode())
        message = BytesParser(policy=policy.default).parsebytes(decoded)
        svc._counter += 1
        message_id = f"msg-{svc._counter}"
        svc.sent.append(
            {
                "id": message_id,
                "to": message["To"],
                "subject": message["Subject"],
                "from": message["From"],
                "body": message.get_content()
                if hasattr(message, "get_content")
                else "",
            }
        )
        return _FakeRequest({"id": message_id})


class _FakeUsers:
    def __init__(self, service):
        self._service = service

    def messages(self):
        return _FakeMessages(self._service)


class FakeGmailService:
    def __init__(self):
        self.sent = []
        self.error = None
        self._counter = 0

    def users(self):
        return _FakeUsers(self)


def drive_transport(service, **config_kwargs):
    """Build a DriveTransport on the fake service with dummy credentials."""
    from gemini_work_bridge.drive import DriveConfig, DriveTransport

    config = DriveConfig(credentials_info=dict(DUMMY_USER_INFO), **config_kwargs)
    return DriveTransport(config, service=service)


def drive_client(service, **config_kwargs):
    """Build a GeminiBridgeClient on the fake service; returns (client, transport)."""
    from gemini_work_bridge.client import GeminiBridgeClient

    transport = drive_transport(service, **config_kwargs)
    return GeminiBridgeClient(transport.config, transport=transport), transport


def make_spec(job_id="job-1"):
    from gemini_work_bridge.contract import JobSpec

    return JobSpec(
        job_id=job_id,
        task_type="csv summary",
        prompt="summarise",
        inputs=[{"path": "data/a.csv"}, {"path": "data/sub/b.json"}],
        expected_outputs=[{"name": "result.json", "format": "json"}],
        timeout_minutes=15,
    )


def result_text(job_id="job-1", status="ok"):
    return json.dumps(
        {
            "schema_version": "1.0",
            "job_id": job_id,
            "status": status,
            "summary": "done",
            "metrics": {},
            "artifacts": [],
            "error": None if status == "ok" else "boom",
        }
    )
