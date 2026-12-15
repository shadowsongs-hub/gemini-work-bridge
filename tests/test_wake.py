"""Wake tests: SMTP send_wake and the Gmail API GmailWake."""

import smtplib
from unittest.mock import MagicMock, patch

import pytest
from fakes import http_error

from gemini_work_bridge.config import SmtpConfig
from gemini_work_bridge.errors import WakeError
from gemini_work_bridge.google_api.gmail import GmailApi
from gemini_work_bridge.wake import GmailWake, send_wake


def test_wake_sends_expected_message():
    server = MagicMock()
    server.__enter__.return_value = server
    with patch(
        "gemini_work_bridge.wake.smtplib.SMTP_SSL",
        return_value=server,
    ):
        send_wake(SmtpConfig(user="me@x", password="p"), "job-1")

    message = server.send_message.call_args.args[0]
    assert message["Subject"] == "[gemini-bridge] job:job-1"
    assert message["From"] == "me@x"
    assert message["To"] == "me@x"
    assert "Please process inbox/job-1/spec.json." in message.get_content()


@pytest.mark.parametrize("side_effect", ["auth", "socket"])
def test_wake_errors_become_wake_error(side_effect):
    server = MagicMock()
    server.__enter__.return_value = server
    if side_effect == "auth":
        server.login.side_effect = smtplib.SMTPAuthenticationError(535, b"no")
    else:
        server.send_message.side_effect = OSError("network down")

    with patch(
        "gemini_work_bridge.wake.smtplib.SMTP_SSL",
        return_value=server,
    ):
        with pytest.raises(WakeError):
            send_wake(SmtpConfig(user="me@x", password="p"), "job-1")


def test_gmail_wake_sends_and_errors(gmail_service):
    api = GmailApi(gmail_service)
    waker = GmailWake(api, recipient="rcpt@example.com")

    waker.send("job-9")

    sent = gmail_service.sent[-1]
    assert sent["to"] == "rcpt@example.com"
    assert sent["subject"] == "[gemini-bridge] job:job-9"
    assert "Gemini Bridge job job-9 has been staged." in sent["body"]
    assert "Please process inbox/job-9/spec.json." in sent["body"]

    gmail_service.error = http_error("send boom")
    with pytest.raises(WakeError) as exc_info:
        waker.send("job-9")
    assert "dummy-refresh-token" not in str(exc_info.value)
