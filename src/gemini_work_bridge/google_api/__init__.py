"""Slim Google client layer: credentials, Drive and Gmail (design D2).

Only the four runtime dependencies (``google-api-python-client`` and
``google-auth`` here) and the standard library. A user OAuth
``authorized_user`` token is the only credential type: a service account has
no Drive quota and no mailbox.
"""

from gemini_work_bridge.google_api.credentials import load_credentials
from gemini_work_bridge.google_api.drive import DriveApi, DriveItem
from gemini_work_bridge.google_api.gmail import GmailApi

__all__ = ["DriveApi", "DriveItem", "GmailApi", "load_credentials"]
