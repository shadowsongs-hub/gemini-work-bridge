"""Minimal Gmail API client (design D2): ``users.messages.send`` only."""

import base64
from email.message import EmailMessage

from googleapiclient.discovery import build


class GmailApi:
    """Thin wrapper over a Gmail v1 service object (real or fake)."""

    def __init__(self, service):
        self._service = service

    @classmethod
    def from_credentials(cls, credentials):
        service = build("gmail", "v1", credentials=credentials)
        return cls(service)

    def send_message(self, to, subject, body, sender="me") -> str:
        message = EmailMessage()
        message["To"] = to
        message["Subject"] = subject
        message["From"] = sender
        message.set_content(body)
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
        result = (
            self._service.users()
            .messages()
            .send(userId="me", body={"raw": raw})
            .execute()
        )
        return result.get("id", "")
