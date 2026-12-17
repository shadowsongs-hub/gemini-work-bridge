"""Minimal Google Drive v3 client (design D2).

Only the methods ``DriveTransport`` calls. Methods let ``HttpError`` and auth
errors reach the caller; the transport maps them to ``BridgeTransportError``.
"""

import io
import mimetypes
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"

# Text outputs must never upload as application/octet-stream (which Drive shows
# as a generic binary). The bridge's own file types get an explicit text MIME;
# only an unknown suffix falls back to mimetypes and then octet-stream.
_UPLOAD_MIME_TYPES = {
    ".jsonl": "text/plain",
    ".json": "text/plain",
    ".md": "text/markdown",
    ".txt": "text/plain",
    ".csv": "text/csv",
}


def guess_upload_mime(name):
    """Return the upload MIME type for a bridge output name.

    The five known text suffixes are explicit so the host's ``mimetypes``
    database cannot turn them into ``application/octet-stream``.
    """
    suffix = Path(name).suffix.lower()
    if suffix in _UPLOAD_MIME_TYPES:
        return _UPLOAD_MIME_TYPES[suffix]
    guessed = mimetypes.guess_type(name)[0]
    if guessed is None or guessed.startswith("application/vnd.google-apps."):
        return "application/octet-stream"
    return guessed


_LIST_FIELDS = (
    "nextPageToken, files(id, name, mimeType, createdTime, modifiedTime, trashed)"
)
_GET_FIELDS = "id, name, mimeType, createdTime, modifiedTime, trashed"


@dataclass(frozen=True)
class DriveItem:
    """One Drive file or folder, with an aware ``created_time``."""

    id: str
    name: str
    mime_type: str
    created_time: datetime
    trashed: bool
    # Last Drive modification; falls back to created_time when Drive sends none.
    modified_time: datetime | None = None


def _parse_created(value):
    if not value:
        return datetime.min.replace(tzinfo=UTC)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _to_item(raw):
    created = _parse_created(raw.get("createdTime"))
    modified = raw.get("modifiedTime")
    return DriveItem(
        id=raw.get("id"),
        name=raw.get("name"),
        mime_type=raw.get("mimeType"),
        created_time=created,
        trashed=raw.get("trashed", False),
        modified_time=_parse_created(modified) if modified else created,
    )


class DriveApi:
    """Thin wrapper over a Drive v3 service object (real or fake)."""

    def __init__(self, service):
        self._service = service

    @classmethod
    def from_credentials(cls, credentials):
        service = build("drive", "v3", credentials=credentials, cache_discovery=False)
        return cls(service)

    @staticmethod
    def _escape_query_value(value):
        return value.replace("\\", "\\\\").replace("'", "\\'")

    def _list(self, query):
        items = []
        page_token = None
        while True:
            response = (
                self._service.files()
                .list(q=query, fields=_LIST_FIELDS, pageToken=page_token)
                .execute()
            )
            for raw in response.get("files", []):
                items.append(_to_item(raw))
            page_token = response.get("nextPageToken")
            if not page_token:
                break
        return items

    def get(self, file_id):
        raw = self._service.files().get(fileId=file_id, fields=_GET_FIELDS).execute()
        return _to_item(raw)

    def find_children(self, parent_id, name=None, folders_only=False):
        query = f"'{parent_id}' in parents and trashed = false"
        if name is not None:
            query += f" and name = '{self._escape_query_value(name)}'"
        if folders_only:
            query += f" and mimeType = '{FOLDER_MIME_TYPE}'"
        return self._list(query)

    def create_folder(self, name, parent_id):
        body = {"name": name, "mimeType": FOLDER_MIME_TYPE, "parents": [parent_id]}
        result = self._service.files().create(body=body, fields="id").execute()
        return result["id"]

    def upload_file(self, local_path, name, parent_id, mime_type=None, file_id=None):
        mime_type = mime_type or guess_upload_mime(name)
        if mime_type.startswith("application/vnd.google-apps."):
            # Never let Drive convert the file by treating it as native.
            mime_type = "application/octet-stream"
        media = MediaFileUpload(str(local_path), mimetype=mime_type, resumable=False)
        files = self._service.files()
        if file_id:
            files.update(fileId=file_id, media_body=media).execute()
            return file_id
        body = {"name": name, "parents": [parent_id], "mimeType": mime_type}
        result = files.create(body=body, media_body=media, fields="id").execute()
        return result["id"]

    def download_bytes(self, file_id):
        request = self._service.files().get_media(fileId=file_id)
        return self._download(request)

    def export_bytes(self, file_id, mime_type):
        """Export a Google-native file (a Doc or Sheet) to ``mime_type``."""
        request = self._service.files().export_media(fileId=file_id, mimeType=mime_type)
        return self._download(request)

    @staticmethod
    def _download(request):
        fh = io.BytesIO()
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _status, done = downloader.next_chunk()
        return fh.getvalue()

    def move(self, file_id, new_name=None, new_parent_id=None):
        kwargs = {"fileId": file_id}
        body = {}
        if new_name is not None:
            body["name"] = new_name
        if new_parent_id is not None:
            current = (
                self._service.files()
                .get(fileId=file_id, fields="id, parents")
                .execute()
            )
            kwargs["addParents"] = new_parent_id
            kwargs["removeParents"] = ",".join(current.get("parents", []))
        if body:
            kwargs["body"] = body
        kwargs["fields"] = "id, name, parents"
        return self._service.files().update(**kwargs).execute()

    def delete(self, file_id):
        self._service.files().delete(fileId=file_id).execute()
