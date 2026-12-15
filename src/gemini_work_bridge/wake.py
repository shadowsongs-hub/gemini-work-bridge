"""Wake pings: SMTP and the Gmail API wake.

Never logs a password or token.
"""

import logging
import smtplib
from email.message import EmailMessage

from google.auth.exceptions import RefreshError, TransportError
from googleapiclient.errors import HttpError

from gemini_work_bridge.contract import wake_subject
from gemini_work_bridge.errors import WakeError

logger = logging.getLogger(__name__)


def _wake_body(job_id):
    return (
        f"Gemini Bridge job {job_id} has been staged. "
        f"Please process inbox/{job_id}/spec.json."
    )


def send_wake(smtp_config, job_id):
    subject = wake_subject(job_id)
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = smtp_config.user
    message["To"] = smtp_config.recipient or smtp_config.user
    message.set_content(_wake_body(job_id))
    try:
        with smtplib.SMTP_SSL(
            smtp_config.host, smtp_config.port, timeout=smtp_config.timeout
        ) as server:
            server.login(smtp_config.user, smtp_config.password)
            server.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        raise WakeError(
            f"failed to send wake ping for job {job_id} via "
            f"{smtp_config.host}:{smtp_config.port}: {exc}"
        ) from exc
    logger.info("sent gemini-bridge wake ping for job %s", job_id)


class GmailWake:
    """Wake via the Gmail API on a :class:`~gemini_work_bridge.google_api.GmailApi`."""

    def __init__(self, api, recipient):
        self.api = api
        self.recipient = recipient

    def send(self, job_id):
        subject = wake_subject(job_id)
        try:
            self.api.send_message(
                to=self.recipient, subject=subject, body=_wake_body(job_id)
            )
        except (HttpError, RefreshError, TransportError) as exc:
            raise WakeError(
                f"failed to send Gmail wake ping for job {job_id} to "
                f"{self.recipient}: {exc} "
                "(if authorization failed, re-authorize the Google credentials)"
            ) from exc
        logger.info("sent gemini-bridge Gmail wake ping for job %s", job_id)
