"""Load a user OAuth ``authorized_user`` JSON (design D2).

A service account cannot work for the bridge (no Drive quota, no mailbox), so
it is rejected with a message that names the supported credential type. No
credential value is logged or placed in a message.
"""

import json

from google.oauth2.credentials import Credentials

_AUTHORIZED_USER_REQUIRED_KEYS = ("client_id", "client_secret", "refresh_token")
_DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
_UNSUPPORTED_TYPE_MESSAGE = (
    "unsupported credentials type: a service account has no Drive quota and "
    "no mailbox; use an authorized_user credentials file instead"
)


def _load_info(path=None, info=None):
    has_path = bool(path)
    has_info = bool(info)
    if has_path == has_info:
        raise ValueError(
            "load_credentials requires exactly one of path and info "
            f"(got path={has_path}, info={has_info})"
        )
    if has_info:
        return dict(info)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_credentials(path=None, info=None) -> Credentials:
    """Build user OAuth credentials from a path or an inline dict."""
    raw = _load_info(path=path, info=info)
    if raw.get("type") != "authorized_user":
        raise ValueError(_UNSUPPORTED_TYPE_MESSAGE)
    for key in _AUTHORIZED_USER_REQUIRED_KEYS:
        if not raw.get(key):
            raise ValueError(
                f"authorized_user credentials are missing required key: {key}"
            )
    authorized_user_info = {
        "type": "authorized_user",
        "client_id": raw["client_id"],
        "client_secret": raw["client_secret"],
        "refresh_token": raw["refresh_token"],
        "token_uri": raw.get("token_uri") or _DEFAULT_TOKEN_URI,
    }
    # No scope override: a refresh token keeps its granted scopes, and asking
    # for other scopes on refresh fails with ``invalid_scope``.
    return Credentials.from_authorized_user_info(authorized_user_info)
