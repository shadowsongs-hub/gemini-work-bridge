"""GeminiBridgeClient: stage, wake, poll, fetch, cleanup, gc.

``status`` reports a job as ``queued``, ``running``, ``ok``, ``error`` or
``not_found``.

A Gemini scheduled task drops a wake that arrives while it is busy, so the caller keeps
a wake log, ``inbox/<job_id>/wakes.json``, and ``rewake_if_stale`` re-sends the
wake for a job that stays ``queued`` (caller-side recovery). The worker never
reads the log.
"""

import json
import logging
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from gemini_work_bridge.contract import (
    JobResult,
    JobSpec,
    WorkerStatus,
    validate_job_id,
)
from gemini_work_bridge.errors import (
    ContractError,
    DriveAmbiguityError,
    GeminiBridgeError,
    JobNotFoundError,
    MissingOutputError,
)
from gemini_work_bridge.payload import check_bundle_size
from gemini_work_bridge.transport import SshTransport
from gemini_work_bridge.wake import send_wake

logger = logging.getLogger(__name__)

WAKE_LOG_NAME = "wakes.json"


@dataclass(frozen=True)
class JobStatus:
    """The five states ``status`` reports (design D3)."""

    state: Literal["queued", "running", "ok", "error", "not_found"]
    result: JobResult | None = None
    started_at: datetime | None = None
    updated_at: datetime | None = None
    worker: str | None = None
    age_seconds: float | None = None

    @property
    def finished(self) -> bool:
        return self.state in ("ok", "error")


class GeminiBridgeClient:
    def __init__(self, config, transport=None, smtp=None, waker=None):
        self.config = config
        self.transport = transport if transport is not None else SshTransport(config)
        self.smtp = smtp
        self.waker = waker

    @property
    def smtp_config(self):
        return self.smtp

    # -- remote layout ------------------------------------------------------
    def _inbox(self, job_id):
        return f"{self.config.remote_root}/inbox/{job_id}"

    def _outbox(self, job_id):
        return f"{self.config.remote_root}/outbox/{job_id}"

    def _result_path(self, job_id):
        return f"{self._outbox(job_id)}/result.json"

    def _status_path(self, job_id):
        return f"{self._outbox(job_id)}/status.json"

    def _wake_log_path(self, job_id):
        return f"{self._inbox(job_id)}/{WAKE_LOG_NAME}"

    def _put_text(self, remote_path, text):
        """Write *text* to *remote_path* through a temp file and a rename."""
        folder, name = remote_path.rsplit("/", 1)
        tmp_file = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".json", delete=False
            ) as fh:
                tmp_file = fh.name
                fh.write(text)
            self.transport.push(tmp_file, f"{folder}/.{name}.tmp")
            self.transport.move(f"{folder}/.{name}.tmp", remote_path)
        finally:
            if tmp_file is not None:
                Path(tmp_file).unlink(missing_ok=True)

    # -- staging ------------------------------------------------------------
    def submit(self, spec, local_data_dir):
        """Stage data first and spec.json last (atomic rename).

        Returns ``"staged"`` or ``"already_done"`` when result.json exists.
        """
        job_id = validate_job_id(spec.job_id)
        local_data_dir = Path(local_data_dir)
        check_bundle_size(local_data_dir)
        for job_input in spec.inputs:
            rel = (
                job_input.path[len("data/") :]
                if job_input.path.startswith("data/")
                else job_input.path
            )
            if not (local_data_dir / rel).is_file():
                raise ContractError(
                    f"spec input {job_input.path!r} does not exist under "
                    f"{local_data_dir}"
                )
        if self.transport.read_text(self._result_path(job_id)) is not None:
            logger.info("gemini-bridge job %s already has a result; skipping", job_id)
            return "already_done"

        inbox = self._inbox(job_id)
        self.transport.mkdir_p(f"{inbox}/data")
        self.transport.push(str(local_data_dir).rstrip("/") + "/", f"{inbox}/data/")
        # Pre-create the outbox before spec.json: the worker that sees the
        # spec must find its result folder already there.
        self.transport.mkdir_p(self._outbox(job_id))

        self._put_text(f"{inbox}/spec.json", spec.model_dump_json(indent=2))
        return "staged"

    def wake(self, job_id):
        """Send the wake ping, then append it to the job's wake log.

        Returns the number of wakes the log holds after this one, or ``None``
        when the log could not be read or written. That failure is logged, not
        raised: the wake itself was sent.
        """
        validate_job_id(job_id)
        if self.waker is not None:
            self.waker.send(job_id)
            recipient = getattr(self.waker, "recipient", None)
        elif self.smtp is not None:
            send_wake(self.smtp, job_id)
            recipient = self.smtp.recipient
        else:
            raise GeminiBridgeError(
                f"no wake configured; cannot send wake ping for job {job_id} "
                "(pass waker= or smtp= to GeminiBridgeClient)"
            )
        sent_at = datetime.now(UTC)
        try:
            entries = self._wake_log(job_id) + [(sent_at, recipient or None)]
            payload = {
                "job_id": job_id,
                "wakes": [moment.isoformat() for moment, _ in entries],
                "recipients": [alias for _, alias in entries],
            }
            self._put_text(self._wake_log_path(job_id), json.dumps(payload))
        except GeminiBridgeError as exc:
            # The wake went out; only its record failed, so the count is unknown.
            logger.warning("could not record the wake of job %s: %s", job_id, exc)
            return None
        return len(entries)

    def wakes(self, job_id):
        """Return the recorded wake times of *job_id*, oldest first.

        A missing, ambiguous or unreadable log reads as no wakes, so a job
        staged by an older client is re-woken at once by ``rewake_if_stale``.
        """
        validate_job_id(job_id)
        return [moment for moment, _ in self._wake_log(job_id)]

    def _wake_log(self, job_id):
        """Return ``(moment, recipient)`` for each wake of *job_id*, oldest first.

        ``recipients`` pairs with ``wakes`` by index (design D1). It is used
        only when both are lists of the same length; otherwise every recipient
        reads as unknown (``None``) and the wakes are still returned. A log
        written before recipients were recorded has no ``recipients`` key.
        """
        try:
            text = self.transport.read_text(self._wake_log_path(job_id))
        except DriveAmbiguityError as exc:
            logger.warning("job %s has an ambiguous wake log: %s", job_id, exc)
            return []
        if text is None:
            return []
        try:
            log = json.loads(text)
            moments = [datetime.fromisoformat(value) for value in log["wakes"]]
        except (ValueError, TypeError, KeyError) as exc:
            logger.warning("job %s has an unreadable wake log: %s", job_id, exc)
            return []
        recipients = log.get("recipients")
        if not (isinstance(recipients, list) and len(recipients) == len(moments)):
            recipients = [None] * len(moments)
        pairs = [
            (moment if moment.tzinfo else moment.replace(tzinfo=UTC), alias)
            for moment, alias in zip(moments, recipients, strict=True)
        ]
        return sorted(pairs, key=lambda pair: pair[0])

    def rewake_if_stale(self, job_id, after_minutes, max_wakes):
        """Re-send the wake of a job still ``queued`` after *after_minutes*.

        Returns ``(status, rewoken, wake_count)``. Only a ``queued`` job is
        re-woken, at most until the log holds *max_wakes* wakes (the first
        wake from ``submit`` counts). A job with no wake log is re-woken at
        once.
        """
        job_status = self.status(job_id)
        if job_status.state != "queued":
            return job_status, False, None
        wakes = self.wakes(job_id)
        if len(wakes) >= max_wakes:
            return job_status, False, len(wakes)
        if wakes and datetime.now(UTC) - wakes[-1] < timedelta(minutes=after_minutes):
            return job_status, False, len(wakes)
        return job_status, True, self.wake(job_id)

    # -- poll / status / fetch / cleanup / gc -------------------------------
    def poll(self, job_id):
        validate_job_id(job_id)
        text = self.transport.read_text(self._result_path(job_id))
        if text is None:
            return None
        return JobResult.parse(text, job_id)

    def status(self, job_id) -> JobStatus:
        """Report ok, error, running, queued or not_found (design D3, D4).

        Reads ``result.json`` (the commit marker), then ``status.json`` (the
        claim), then ``inbox/<id>/spec.json`` (the submit marker).
        """
        validate_job_id(job_id)
        text = self.transport.read_text(self._result_path(job_id))
        if text is not None:
            result = JobResult.parse(text, job_id)
            return JobStatus(state=result.status, result=result)
        running = self._read_claim(job_id)
        if running is not None:
            return running
        if self.transport.exists(f"{self._inbox(job_id)}/spec.json"):
            return JobStatus(state="queued")
        return JobStatus(state="not_found")

    def _read_claim(self, job_id):
        """Return a ``running`` JobStatus when status.json exists, else None.

        The file's presence proves the claim, so an unparseable file or two
        files sharing the name still mean ``running`` with no claim fields
        (design D4): an LLM worker's formatting must not turn a running job
        into a CLI failure.
        """
        path = self._status_path(job_id)
        try:
            text = self.transport.read_text(path)
        except DriveAmbiguityError as exc:
            logger.warning(
                "gemini-bridge job %s has an ambiguous status.json: %s", job_id, exc
            )
            return JobStatus(state="running")
        if text is None:
            return None
        try:
            claim = WorkerStatus.parse(text, job_id)
        except ContractError as exc:
            logger.warning(
                "gemini-bridge job %s has an unparseable status.json: %s", job_id, exc
            )
            return JobStatus(state="running")
        now = datetime.now(UTC)
        return JobStatus(
            state="running",
            started_at=claim.started_at,
            updated_at=claim.updated_at,
            worker=claim.worker,
            age_seconds=(now - claim.started_at).total_seconds(),
        )

    def fetch(self, job_id, local_dir):
        validate_job_id(job_id)
        job_status = self.status(job_id)
        if job_status.state == "not_found":
            raise JobNotFoundError(
                f"job {job_id} not found under {self.config.remote_root}"
            )
        if not job_status.finished:
            raise ContractError(
                f"job {job_id} is {job_status.state}; no result.json yet under "
                f"{self._outbox(job_id)}"
            )
        result = job_status.result
        local_dir = Path(local_dir)
        local_dir.mkdir(parents=True, exist_ok=True)
        self.transport.pull(
            f"{self._outbox(job_id)}/", str(local_dir).rstrip("/") + "/"
        )
        self._check_expected_outputs(job_id, result, local_dir)
        return result

    def _check_expected_outputs(self, job_id, result, local_dir):
        """Fail ``ok`` results whose expected outputs are absent after the pull.

        The check is best-effort on the spec side: a missing spec.json or one
        that does not parse logs a warning and skips the check, so an old job
        never becomes a hard failure. An ``error`` result is never checked: the
        worker legitimately wrote no outputs.
        """
        if result is None or result.status != "ok":
            return
        text = self.transport.read_text(f"{self._inbox(job_id)}/spec.json")
        if text is None:
            return
        try:
            spec = JobSpec.model_validate_json(text)
        except ValueError as exc:
            logger.warning(
                "gemini-bridge job %s has an unparseable spec.json; skipping "
                "the expected-output check: %s",
                job_id,
                exc,
            )
            return
        missing = sorted(
            output.name
            for output in spec.expected_outputs
            if not (local_dir / output.name).is_file()
        )
        if missing:
            raise MissingOutputError(missing, job_id=job_id)

    def cleanup(self, job_id):
        validate_job_id(job_id)
        self.transport.remove_tree(self._inbox(job_id))
        self.transport.remove_tree(self._outbox(job_id))

    def gc(self, older_than_days=14):
        days = int(older_than_days)
        if days < 0:
            raise ValueError(f"older_than_days must be >= 0: {older_than_days!r}")
        self.transport.gc(self.config.remote_root, days)
