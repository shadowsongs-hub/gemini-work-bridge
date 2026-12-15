"""Configuration tests: env parsing, remote root rule, secret-free repr."""

import pytest

from gemini_work_bridge.config import (
    BridgeConfig,
    SmtpConfig,
    resolve_remote_root,
)


def test_config_from_env_defaults(monkeypatch):
    monkeypatch.setenv("GEMINI_BRIDGE_SSH_HOST", "mac-host")
    monkeypatch.setenv("GEMINI_BRIDGE_SSH_USER", "someone")
    for key in (
        "GEMINI_BRIDGE_SSH_PORT",
        "GEMINI_BRIDGE_SSH_KEY_FILE",
        "GEMINI_BRIDGE_REMOTE_ROOT",
        "GEMINI_BRIDGE_SSH_STRICT_HOST_KEY_CHECKING",
        "GEMINI_BRIDGE_SSH_KNOWN_HOSTS_FILE",
    ):
        monkeypatch.delenv(key, raising=False)

    config = BridgeConfig.from_env()

    assert config.port == 22
    assert config.remote_root == "gemini-bridge"
    assert config.strict_host_key_checking == "yes"


def test_config_from_env_missing_required_names_key(monkeypatch):
    monkeypatch.delenv("GEMINI_BRIDGE_SSH_HOST", raising=False)
    with pytest.raises(ValueError, match="GEMINI_BRIDGE_SSH_HOST"):
        BridgeConfig.from_env()


@pytest.mark.parametrize(
    "raw,expected",
    [("~/gemini-bridge", "gemini-bridge"), ("/srv/gb", "/srv/gb")],
)
def test_config_remote_root_resolution(raw, expected):
    assert resolve_remote_root(raw) == expected
    assert BridgeConfig(host="h", user="u", remote_root=raw).remote_root == expected


@pytest.mark.parametrize("raw", ["~", ""])
def test_config_remote_root_rejects_bare_tilde_and_empty(raw):
    with pytest.raises(ValueError):
        BridgeConfig(host="h", user="u", remote_root=raw)


def test_config_smtp_password_hidden_and_recipient_defaults():
    config = SmtpConfig(user="u", password="secret")

    assert "secret" not in repr(config)
    assert config.recipient == "u"
