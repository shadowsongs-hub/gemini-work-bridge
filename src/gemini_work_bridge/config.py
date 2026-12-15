"""Bridge configuration. No hardcoded host, user, recipient or secret."""

import os
from dataclasses import dataclass, field


def resolve_remote_root(remote_root):
    """Apply the ``~/`` rule: ``~/x`` -> ``x`` (login-home relative).

    ssh and rsync resolve a relative remote path from the home folder, and
    every path then goes through ``shlex.quote`` with no ``~`` expansion
    problem. An absolute value stays absolute; a bare ``~`` or an empty
    value raises ValueError.
    """
    if remote_root is None or remote_root == "" or remote_root == "~":
        raise ValueError(f"remote_root must not be empty or bare '~': {remote_root!r}")
    if remote_root.startswith("~/"):
        return remote_root[2:]
    if remote_root.startswith("~"):
        raise ValueError(f"remote_root '~user' form is not supported: {remote_root!r}")
    return remote_root


def _required_env(env, key):
    value = env.get(key)
    if not value:
        raise ValueError(f"required environment variable {key} is not set")
    return value


def _optional_int_env(env, key):
    raw = env.get(key)
    if raw is None or raw == "":
        return None
    return int(raw)


@dataclass
class BridgeConfig:
    host: str
    user: str
    port: int = 22
    key_file: str | None = None
    remote_root: str = "~/gemini-bridge"
    strict_host_key_checking: str = "yes"
    known_hosts_file: str | None = None
    connect_timeout: int = 15
    command_timeout: int = 600

    def __post_init__(self):
        if not self.host:
            raise ValueError("BridgeConfig.host is required")
        if not self.user:
            raise ValueError("BridgeConfig.user is required")
        self.remote_root = resolve_remote_root(self.remote_root)
        self.port = int(self.port)

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        return cls(
            host=_required_env(env, "GEMINI_BRIDGE_SSH_HOST"),
            user=_required_env(env, "GEMINI_BRIDGE_SSH_USER"),
            port=_optional_int_env(env, "GEMINI_BRIDGE_SSH_PORT") or 22,
            key_file=env.get("GEMINI_BRIDGE_SSH_KEY_FILE") or None,
            remote_root=env.get("GEMINI_BRIDGE_REMOTE_ROOT") or "~/gemini-bridge",
            strict_host_key_checking=env.get(
                "GEMINI_BRIDGE_SSH_STRICT_HOST_KEY_CHECKING"
            )
            or "yes",
            known_hosts_file=env.get("GEMINI_BRIDGE_SSH_KNOWN_HOSTS_FILE") or None,
        )


@dataclass
class SmtpConfig:
    user: str
    password: str = field(repr=False)
    host: str = "smtp.gmail.com"
    port: int = 465
    recipient: str | None = None
    timeout: int = 30

    def __post_init__(self):
        if not self.user:
            raise ValueError("SmtpConfig.user is required")
        if not self.password:
            raise ValueError("SmtpConfig.password is required")
        self.port = int(self.port)
        if self.recipient is None:
            self.recipient = self.user

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        return cls(
            host=env.get("GEMINI_BRIDGE_SMTP_HOST") or "smtp.gmail.com",
            port=_optional_int_env(env, "GEMINI_BRIDGE_SMTP_PORT") or 465,
            user=_required_env(env, "GEMINI_BRIDGE_SMTP_USER"),
            password=_required_env(env, "GEMINI_BRIDGE_SMTP_PASSWORD"),
            recipient=env.get("GEMINI_BRIDGE_SMTP_RECIPIENT") or None,
        )
