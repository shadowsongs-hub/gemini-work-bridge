"""Google Drive transport for the Gemini Bridge.

The client builds POSIX-style paths (``<root>/inbox/<job>/...``); this
transport resolves each segment to a Drive folder id, caching folder ids per
instance. Ambiguous names raise :class:`DriveAmbiguityError`; Google/network
faults become :class:`BridgeTransportError` so callers retry the way they do
for ssh.
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from google.auth.exceptions import RefreshError, TransportError
from googleapiclient.errors import HttpError

from gemini_work_bridge.client import GeminiBridgeClient
from gemini_work_bridge.errors import BridgeTransportError, DriveAmbiguityError
from gemini_work_bridge.google_api.credentials import load_credentials
from gemini_work_bridge.google_api.drive import (
    FOLDER_MIME_TYPE,
    DriveApi,
    guess_upload_mime,
)
from gemini_work_bridge.google_api.gmail import GmailApi
from gemini_work_bridge.wake import GmailWake

logger = logging.getLogger(__name__)

_FOLDER_MIME_TYPE = FOLDER_MIME_TYPE
_GOOGLE_NATIVE_PREFIX = "application/vnd.google-apps."
_GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"
_GOOGLE_SHEET_MIME_TYPE = "application/vnd.google-apps.spreadsheet"

# A Google Doc has no on-disk extension, so pick the export format from the
# name the worker gave it. Markdown keeps its markup; every other bridge text
# format exports as plain text.
_DOC_EXPORT_MIME_BY_SUFFIX = {
    ".md": "text/markdown",
    ".txt": "text/plain",
    ".json": "text/plain",
    ".jsonl": "text/plain",
    ".csv": "text/plain",
}


def _doc_export_mime(name):
    return _DOC_EXPORT_MIME_BY_SUFFIX.get(Path(name).suffix.lower(), "text/plain")


@dataclass
class DriveConfig:
    credentials_path: str | None = None
    credentials_info: dict | None = field(default=None, repr=False)
    root_folder_id: str | None = None
    root_folder_name: str = "gemini-bridge"
    recipient: str | None = None

    @property
    def remote_root(self):
        return self.root_folder_name

    def __post_init__(self):
        has_path = bool(self.credentials_path)
        has_info = bool(self.credentials_info)
        if has_path == has_info:
            raise ValueError(
                "DriveConfig requires exactly one of credentials_path and "
                "credentials_info"
            )
        if not self.root_folder_name or "/" in self.root_folder_name:
            raise ValueError(
                f"DriveConfig.root_folder_name must be a single folder name "
                f"with no '/': {self.root_folder_name!r}"
            )


def _load_credentials(config):
    if config.credentials_path:
        return load_credentials(path=config.credentials_path)
    return load_credentials(info=config.credentials_info)


class DriveTransport:
    def __init__(self, config, api=None, service=None):
        self.config = config
        if api is not None:
            self._api = api
        elif service is not None:
            self._api = DriveApi(service)
        else:
            self._api = DriveApi.from_credentials(_load_credentials(config))
        self._folder_cache = {}

    # -- helpers -------------------------------------------------------------

    def _guard(self, func, *args, **kwargs):
        try:
            return func(*args, **kwargs)
        except DriveAmbiguityError:
            raise
        except (HttpError, RefreshError, TransportError, OSError) as exc:
            raise BridgeTransportError(
                f"Google Drive operation failed: {exc} "
                "(if authorization failed, re-authorize the Google credentials)"
            ) from exc

    def _segments(self, path):
        cleaned = str(path).strip("/")
        segments = [seg for seg in cleaned.split("/") if seg]
        if not segments or segments[0] != self.config.remote_root:
            raise BridgeTransportError(
                f"Drive path {path!r} must start with the bridge root "
                f"{self.config.remote_root!r}"
            )
        return segments

    def _root_id(self):
        root_name = self.config.remote_root
        if root_name in self._folder_cache:
            return self._folder_cache[root_name]
        if self.config.root_folder_id:
            info = self._guard(self._api.get, self.config.root_folder_id)
            if info.mime_type != _FOLDER_MIME_TYPE or info.trashed:
                raise BridgeTransportError(
                    f"root_folder_id {self.config.root_folder_id!r} is not a "
                    "live Drive folder"
                )
            root_id = info.id
        else:
            matches = self._guard(self._api.find_children, "root", root_name, True)
            if len(matches) > 1:
                raise DriveAmbiguityError(
                    path=root_name,
                    name=root_name,
                    parent_id="root",
                    ids=[m.id for m in matches],
                )
            if matches:
                root_id = matches[0].id
            else:
                root_id = self._guard(self._api.create_folder, root_name, "root")
        self._folder_cache[root_name] = root_id
        return root_id

    def _root_exists(self):
        root_name = self.config.remote_root
        if self.config.root_folder_id:
            return True
        matches = self._guard(self._api.find_children, "root", root_name, True)
        if len(matches) > 1:
            raise DriveAmbiguityError(
                path=root_name,
                name=root_name,
                parent_id="root",
                ids=[m.id for m in matches],
            )
        return bool(matches)

    def _resolve_folder(self, path, create=False):
        segments = self._segments(path)
        parent_id = self._root_id()
        current = segments[0]
        for segment in segments[1:]:
            current = f"{current}/{segment}"
            cached = self._folder_cache.get(current)
            if cached is not None:
                parent_id = cached
                continue
            matches = self._guard(self._api.find_children, parent_id, segment, True)
            if len(matches) > 1:
                raise DriveAmbiguityError(
                    path="/".join(segments),
                    name=segment,
                    parent_id=parent_id,
                    ids=[m.id for m in matches],
                )
            if matches:
                parent_id = matches[0].id
            elif create:
                parent_id = self._guard(self._api.create_folder, segment, parent_id)
            else:
                return None
            self._folder_cache[current] = parent_id
        return parent_id

    def _find_one(self, parent_id, name, path, folders_only=False):
        matches = self._guard(self._api.find_children, parent_id, name, folders_only)
        if len(matches) > 1:
            raise DriveAmbiguityError(
                path=path,
                name=name,
                parent_id=parent_id,
                ids=[m.id for m in matches],
            )
        return matches[0] if matches else None

    def _invalidate_under(self, path):
        prefix = str(path).strip("/")
        for key in [
            k for k in self._folder_cache if k == prefix or k.startswith(prefix + "/")
        ]:
            del self._folder_cache[key]

    # -- transport interface -------------------------------------------------

    def exists(self, path):
        """True when the Drive path names a live file or folder (design D3)."""
        segments = self._segments(path)
        if len(segments) == 1:
            return self._root_exists()
        parent_path = "/".join(segments[:-1]) or segments[0]
        parent_id = self._resolve_folder(parent_path)
        if parent_id is None:
            return False
        return self._find_one(parent_id, segments[-1], "/".join(segments)) is not None

    def read_text(self, path):
        segments = self._segments(path)
        parent_path = "/".join(segments[:-1]) or segments[0]
        parent_id = self._resolve_folder(parent_path)
        if parent_id is None:
            return None
        match = self._find_one(parent_id, segments[-1], "/".join(segments))
        if match is None or match.mime_type == _FOLDER_MIME_TYPE:
            return None
        data = self._guard(self._api.download_bytes, match.id)
        return data.decode("utf-8")

    def list_dir(self, path):
        """Return the live children of the folder at *path*, or [] when absent."""
        folder_id = self._resolve_folder(path)
        if folder_id is None:
            return []
        return self._guard(self._api.find_children, folder_id)

    def mkdir_p(self, path):
        self._resolve_folder(path, create=True)

    def _upload_file(self, local_path, dest_folder_path, name):
        parent_id = self._resolve_folder(dest_folder_path, create=True)
        existing = self._find_one(parent_id, name, f"{dest_folder_path}/{name}")
        if existing is not None and existing.mime_type == _FOLDER_MIME_TYPE:
            raise BridgeTransportError(
                f"Drive path {dest_folder_path}/{name} is a folder; "
                "cannot upload a file over it"
            )
        mime_type = guess_upload_mime(name)
        self._guard(
            self._api.upload_file,
            str(local_path),
            name,
            parent_id,
            mime_type,
            existing.id if existing else None,
        )

    def push(self, local, remote):
        local_str = str(local)
        local_path = Path(local)
        remote_clean = str(remote).rstrip("/")
        if local_path.is_dir() or local_str.endswith("/"):
            # rsync-style folder push: contents land in the remote folder.
            self._resolve_folder(remote_clean, create=True)
            if not local_path.is_dir():
                raise BridgeTransportError(f"push source {local_str!r} is not a folder")
            for entry in sorted(local_path.rglob("*")):
                rel = entry.relative_to(local_path).as_posix()
                if entry.is_dir():
                    self._resolve_folder(f"{remote_clean}/{rel}", create=True)
                elif entry.is_file():
                    relative_parent = entry.parent.relative_to(local_path).as_posix()
                    dest_folder = f"{remote_clean}/{relative_parent}"
                    if entry.parent == local_path:
                        dest_folder = remote_clean
                    self._upload_file(entry, dest_folder, entry.name)
            return
        segments = self._segments(remote_clean)
        parent_path = "/".join(segments[:-1])
        self._upload_file(local_path, parent_path, segments[-1])

    def _pull_folder(self, folder_id, local_dir):
        children = self._guard(self._api.find_children, folder_id)
        local_dir = Path(local_dir)
        local_dir.mkdir(parents=True, exist_ok=True)
        for child in sorted(children, key=lambda c: c.name or ""):
            if child.mime_type == _FOLDER_MIME_TYPE:
                self._pull_folder(child.id, local_dir / child.name)
            elif child.mime_type == _GOOGLE_DOC_MIME_TYPE:
                data = self._guard(
                    self._api.export_bytes, child.id, _doc_export_mime(child.name)
                )
                (local_dir / child.name).write_bytes(data)
            elif (
                child.mime_type == _GOOGLE_SHEET_MIME_TYPE
                and child.name.lower().endswith(".csv")
            ):
                data = self._guard(self._api.export_bytes, child.id, "text/csv")
                (local_dir / child.name).write_bytes(data)
            elif child.mime_type.startswith(_GOOGLE_NATIVE_PREFIX):
                logger.warning(
                    "skipping Google-native file %s (%s) in gemini-bridge pull",
                    child.name,
                    child.mime_type,
                )
            else:
                data = self._guard(self._api.download_bytes, child.id)
                (local_dir / child.name).write_bytes(data)

    def pull(self, remote, local):
        folder_id = self._resolve_folder(str(remote).rstrip("/"))
        if folder_id is None:
            raise BridgeTransportError(
                f"Drive folder {remote!r} does not exist; cannot pull"
            )
        self._pull_folder(folder_id, Path(local))

    def move(self, src, dst):
        src_segments = self._segments(src)
        dst_segments = self._segments(dst)
        src_parent = self._resolve_folder("/".join(src_segments[:-1]))
        if src_parent is None:
            raise BridgeTransportError(f"Drive path {src!r} does not exist")
        src_item = self._find_one(src_parent, src_segments[-1], "/".join(src_segments))
        if src_item is None:
            raise BridgeTransportError(f"Drive path {src!r} does not exist")
        dst_parent_path = "/".join(dst_segments[:-1])
        dst_parent = self._resolve_folder(dst_parent_path)
        if dst_parent is None:
            raise BridgeTransportError(
                f"destination folder {dst_parent_path!r} does not exist"
            )
        existing = self._find_one(dst_parent, dst_segments[-1], "/".join(dst_segments))
        # Move the source first and delete the overwritten destination only
        # after it succeeded, so a failed move never loses the old file.
        self._guard(
            self._api.move,
            src_item.id,
            dst_segments[-1],
            dst_parent if dst_parent != src_parent else None,
        )
        if existing is not None and existing.id != src_item.id:
            self._guard(self._api.delete, existing.id)
        self._invalidate_under("/".join(src_segments))
        self._invalidate_under("/".join(dst_segments))

    def remove_tree(self, path):
        segments = self._segments(path)
        if len(segments) < 3:
            raise BridgeTransportError(
                f"refusing to delete Drive path {path!r}: it is not a job "
                "folder (<root>/inbox|outbox/<job_id>)"
            )
        parent_id = self._resolve_folder("/".join(segments[:-1]))
        if parent_id is None:
            return
        match = self._find_one(parent_id, segments[-1], "/".join(segments))
        if match is None:
            return
        self._guard(self._api.delete, match.id)
        self._invalidate_under("/".join(segments))

    def gc(self, root, older_than_days):
        cutoff = datetime.now(UTC) - timedelta(days=int(older_than_days))
        for sub in ("inbox", "outbox"):
            folder_id = self._resolve_folder(f"{root}/{sub}")
            if folder_id is None:
                continue
            children = self._guard(self._api.find_children, folder_id, None, True)
            for child in children:
                if child.created_time < cutoff:
                    self._guard(self._api.delete, child.id)
                    self._invalidate_under(f"{root}/{sub}/{child.name}")


def build_drive_client(config, wake=True):
    """Build a client on DriveTransport, with a Gmail wake by default.

    ``wake=True`` needs a recipient: there is no built-in default (design D4).
    """
    if wake and not config.recipient:
        raise ValueError(
            "wake needs a recipient: set DriveConfig.recipient, --recipient "
            "or GEMINI_BRIDGE_WAKE_RECIPIENT"
        )
    credentials = _load_credentials(config)
    transport = DriveTransport(config, api=DriveApi.from_credentials(credentials))
    waker = None
    if wake:
        waker = GmailWake(
            GmailApi.from_credentials(credentials), recipient=config.recipient
        )
    return GeminiBridgeClient(config, transport=transport, waker=waker)
