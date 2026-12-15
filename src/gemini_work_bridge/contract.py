"""Wire contract models for the Gemini Bridge.

``spec.json`` is written by the producer (``extra="forbid"``: an unknown field
is a bug); ``result.json`` and ``status.json`` are written by the LLM worker
(``extra="ignore"``: an extra key must not fail a good result).
"""

import json
import re
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from gemini_work_bridge.errors import ContractError

SCHEMA_VERSION = "1.0"

_JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def validate_job_id(job_id):
    """Return ``job_id`` unchanged or raise ContractError."""
    if not isinstance(job_id, str) or not _JOB_ID_RE.match(job_id):
        raise ContractError(f"invalid job_id: {job_id!r}")
    return job_id


def wake_subject(job_id):
    return f"[gemini-bridge] job:{validate_job_id(job_id)}"


def _has_dotdot_segment(path):
    return ".." in path.replace("\\", "/").split("/")


class JobInput(BaseModel):
    path: str
    description: str = ""

    @field_validator("path")
    @classmethod
    def _path_within_data(cls, value):
        if not value.startswith("data/") or _has_dotdot_segment(value):
            raise ValueError(f"input path must be relative under data/: {value!r}")
        return value


class ExpectedOutput(BaseModel):
    name: str
    format: str

    @field_validator("name")
    @classmethod
    def _plain_filename(cls, value):
        if not value or "/" in value or value in (".", ".."):
            raise ValueError(
                f"expected output name must be a plain file name: {value!r}"
            )
        return value


class JobSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = SCHEMA_VERSION
    job_id: str
    task_type: str = "job"
    prompt: str
    inputs: list[JobInput] = Field(default_factory=list)
    expected_outputs: list[ExpectedOutput] = Field(default_factory=list)
    timeout_minutes: int = Field(gt=0)

    @field_validator("job_id")
    @classmethod
    def _valid_job_id(cls, value):
        return validate_job_id(value)

    @field_validator("task_type", "prompt")
    @classmethod
    def _non_empty(cls, value):
        if not value or not value.strip():
            raise ValueError("must not be empty")
        return value


class ResultArtifact(BaseModel):
    name: str
    path: str

    @field_validator("path")
    @classmethod
    def _path_shape(cls, value):
        parts = value.replace("\\", "/").split("/")
        if len(parts) < 3 or parts[0] != "outbox" or _has_dotdot_segment(value):
            raise ValueError(f"artifact path must be outbox/<job_id>/<file>: {value!r}")
        return value


class JobResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: Literal["1.0"] = SCHEMA_VERSION
    job_id: str
    status: Literal["ok", "error"]
    summary: str = ""
    metrics: dict[str, Any] = Field(default_factory=dict)
    artifacts: list[ResultArtifact] = Field(default_factory=list)
    error: str | None = None

    @model_validator(mode="after")
    def _check_status_and_artifacts(self):
        validate_job_id(self.job_id)
        if self.status == "error" and not (self.error and self.error.strip()):
            raise ValueError("status 'error' requires a non-empty error")
        prefix = f"outbox/{self.job_id}/"
        for artifact in self.artifacts:
            if not artifact.path.startswith(prefix):
                raise ValueError(
                    f"artifact path {artifact.path!r} is not under {prefix!r}"
                )
        return self

    @classmethod
    def parse(cls, text, expected_job_id):
        """Parse result.json text, raising ContractError on any problem."""
        validate_job_id(expected_job_id)
        try:
            data = json.loads(text)
        except (TypeError, ValueError) as exc:
            raise ContractError(f"result.json is not valid JSON: {exc}") from exc
        try:
            result = cls.model_validate(data)
        except ValidationError as exc:
            raise ContractError(f"result.json fails the v1.0 schema: {exc}") from exc
        if result.job_id != expected_job_id:
            raise ContractError(
                f"result.json job_id {result.job_id!r} != expected {expected_job_id!r}"
            )
        return result


def _as_utc(value):
    """Return ``value`` in UTC; a value with no zone is read as UTC (design D2)."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class WorkerStatus(BaseModel):
    """``outbox/<job_id>/status.json``: the worker's claim and heartbeat.

    Additive inside schema ``1.0`` (design D1, D2). An old worker never writes
    it; ``result.json`` stays the commit marker and the only source of ``ok``
    and ``error``.
    """

    model_config = ConfigDict(extra="ignore")

    schema_version: Literal["1.0"] = SCHEMA_VERSION
    job_id: str
    state: Literal["running"]
    started_at: datetime
    worker: str = ""
    updated_at: datetime | None = None

    @field_validator("job_id")
    @classmethod
    def _valid_job_id(cls, value):
        return validate_job_id(value)

    @field_validator("started_at", "updated_at")
    @classmethod
    def _utc_timestamps(cls, value):
        return _as_utc(value)

    @classmethod
    def parse(cls, text, expected_job_id):
        """Parse status.json text, raising ContractError on any problem."""
        validate_job_id(expected_job_id)
        try:
            data = json.loads(text)
        except (TypeError, ValueError) as exc:
            raise ContractError(f"status.json is not valid JSON: {exc}") from exc
        try:
            status = cls.model_validate(data)
        except ValidationError as exc:
            raise ContractError(f"status.json fails the v1.0 schema: {exc}") from exc
        if status.job_id != expected_job_id:
            raise ContractError(
                f"status.json job_id {status.job_id!r} != expected {expected_job_id!r}"
            )
        return status
