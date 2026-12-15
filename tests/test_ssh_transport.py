"""SshTransport tests. ``subprocess.run`` is always patched; no real ssh."""

import shlex
import subprocess
from unittest.mock import patch

import pytest

from gemini_work_bridge.config import BridgeConfig
from gemini_work_bridge.errors import BridgeTransportError
from gemini_work_bridge.transport import SshTransport


def _completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


def _transport():
    return SshTransport(BridgeConfig(host="h", user="u"))


@pytest.mark.parametrize(
    "completed,expected",
    [
        (_completed(0, stdout="{}"), "{}"),
        (_completed(1), None),
    ],
)
def test_transport_read_text(completed, expected):
    transport = _transport()
    with patch(
        "gemini_work_bridge.transport.subprocess.run",
        return_value=completed,
    ):
        assert transport.read_text("gemini-bridge/outbox/j/result.json") == expected


@pytest.mark.parametrize("returncode,expected", [(0, True), (1, False)])
def test_transport_exists(returncode, expected):
    transport = _transport()
    with patch(
        "gemini_work_bridge.transport.subprocess.run",
        return_value=_completed(returncode),
    ) as run:
        assert transport.exists("gemini-bridge/outbox/j") is expected

    # the remote command is a quoted ``test -e`` on the given path
    remote_cmd = run.call_args.args[0][-1]
    assert remote_cmd == f"test -e {shlex.quote('gemini-bridge/outbox/j')}"


def test_transport_exists_transport_error_raises_with_stderr():
    transport = _transport()
    with patch(
        "gemini_work_bridge.transport.subprocess.run",
        return_value=_completed(255, stderr="Connection refused"),
    ):
        with pytest.raises(BridgeTransportError, match="Connection refused"):
            transport.exists("gemini-bridge/outbox/j")


def test_transport_exit_255_raises_with_stderr():
    transport = _transport()
    with patch(
        "gemini_work_bridge.transport.subprocess.run",
        return_value=_completed(255, stderr="Connection refused"),
    ):
        with pytest.raises(BridgeTransportError, match="Connection refused"):
            transport.mkdir_p("gemini-bridge/inbox/j/data")


@pytest.mark.parametrize("operation", ["ssh", "rsync"])
def test_transport_missing_binary_raises_clear_error(operation):
    transport = _transport()
    with patch(
        "gemini_work_bridge.transport.subprocess.run",
        side_effect=FileNotFoundError(2, "No such file"),
    ):
        with pytest.raises(BridgeTransportError, match="not found"):
            if operation == "ssh":
                transport.mkdir_p("gemini-bridge/inbox/j/data")
            else:
                transport.push("local/", "gemini-bridge/inbox/j/data/")


def test_transport_push_uses_argv_and_quotes_remote_path(tmp_path):
    transport = _transport()
    local = tmp_path / "a b;rm"
    local.mkdir()
    remote = "gemini-bridge/inbox/j ob;evil/data/"
    with patch(
        "gemini_work_bridge.transport.subprocess.run",
        return_value=_completed(0),
    ) as run:
        transport.push(str(local), remote)

    argv = run.call_args.args[0]
    assert isinstance(argv, list)
    assert run.call_args.kwargs.get("shell") in (None, False)
    assert shlex.quote(remote) in argv[-1]
    flags = [arg for arg in argv if arg.startswith("-")]
    # rsync flags are only -a / -e (the -e value embeds ssh options as text)
    assert "-a" in argv and "-e" in argv
    assert "--mkpath" not in argv
    assert flags == ["-a", "-e"]
