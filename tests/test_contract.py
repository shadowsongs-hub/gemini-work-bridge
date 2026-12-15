"""Contract tests: job id regex, spec/result schema, wake subject."""

import json

import pytest

from gemini_work_bridge.contract import (
    JobResult,
    JobSpec,
    WorkerStatus,
    validate_job_id,
    wake_subject,
)
from gemini_work_bridge.errors import ContractError

PAGE_SPEC = {
    "schema_version": "1.0",
    "job_id": "20261213-retro-0042",
    "task_type": "transcript_retro",
    "prompt": "...",
    "inputs": [{"path": "data/runs.db", "description": "..."}],
    "expected_outputs": [{"name": "report.md", "format": "markdown"}],
    "timeout_minutes": 15,
}

PAGE_RESULT = {
    "schema_version": "1.0",
    "job_id": "20261213-retro-0042",
    "status": "ok",
    "summary": "...",
    "metrics": {"runs_analyzed": 42},
    "artifacts": [
        {
            "name": "report.md",
            "path": "outbox/20261213-retro-0042/report.md",
        }
    ],
    "error": None,
}


PAGE_STATUS = {
    "schema_version": "1.0",
    "job_id": "20261213-retro-0042",
    "state": "running",
    "started_at": "2026-12-13T10:00:00Z",
    "worker": "scheduled-task-1",
}


@pytest.mark.parametrize("job_id", ["20261213-retro-0042", "a.b_c-1"])
def test_validate_job_id_accepts_valid(job_id):
    assert validate_job_id(job_id) == job_id


@pytest.mark.parametrize("job_id", ["", "../x", "a/b", "a b", ".hidden", "x" * 129])
def test_validate_job_id_rejects_invalid(job_id):
    with pytest.raises(ContractError):
        validate_job_id(job_id)


def test_contract_spec_roundtrip_and_rejections():
    from pydantic import ValidationError

    spec = JobSpec(**PAGE_SPEC)
    assert spec.model_dump(mode="json") == PAGE_SPEC

    default_spec = JobSpec(job_id="job-1", prompt="summarise", timeout_minutes=15)
    assert default_spec.task_type == "job"

    for mutate in (
        lambda d: d.update(unknown_key=1),
        lambda d: d.update(inputs=[{"path": "runs.db"}]),
        lambda d: d.update(timeout_minutes=0),
    ):
        bad = json.loads(json.dumps(PAGE_SPEC))
        mutate(bad)
        with pytest.raises(ValidationError):
            JobSpec(**bad)


def test_contract_result_parse_accepts_page_example_and_extra_keys():
    payload = dict(PAGE_RESULT, unexpected_llm_key="ignored")
    result = JobResult.parse(json.dumps(payload), "20261213-retro-0042")

    assert result.status == "ok"
    assert len(result.artifacts) == 1
    assert result.artifacts[0].name == "report.md"


@pytest.mark.parametrize(
    "text",
    [
        "not json{",
        json.dumps(dict(PAGE_RESULT, schema_version="2.0")),
        json.dumps(dict(PAGE_RESULT, status="error", error=None)),
        json.dumps(dict(PAGE_RESULT, job_id="other-job")),
        json.dumps(
            dict(
                PAGE_RESULT,
                artifacts=[{"name": "x", "path": "outbox/other-job/x"}],
            )
        ),
        json.dumps(
            dict(
                PAGE_RESULT,
                artifacts=[
                    {
                        "name": "x",
                        "path": "outbox/20261213-retro-0042/../x",
                    }
                ],
            )
        ),
    ],
)
def test_contract_result_parse_rejects_bad_results(text):
    with pytest.raises(ContractError):
        JobResult.parse(text, PAGE_RESULT["job_id"])


def test_contract_wake_subject():
    assert wake_subject("job-1") == "[gemini-bridge] job:job-1"


@pytest.mark.parametrize(
    "started_at,updated_at",
    [
        ("2026-12-13T10:00:00Z", None),
        ("2026-12-13T10:00:00+00:00", "2026-12-13T10:05:00Z"),
        ("2026-12-13T10:00:00", None),
    ],
)
def test_contract_worker_status_parse_accepts_page_example(started_at, updated_at):
    payload = dict(PAGE_STATUS, started_at=started_at, unexpected_llm_key="ignored")
    if updated_at is not None:
        payload["updated_at"] = updated_at

    status = WorkerStatus.parse(json.dumps(payload), PAGE_STATUS["job_id"])

    assert status.state == "running"
    assert status.worker == "scheduled-task-1"
    assert status.started_at.utcoffset().total_seconds() == 0
    if updated_at is None:
        assert status.updated_at is None
    else:
        assert status.updated_at.utcoffset().total_seconds() == 0


@pytest.mark.parametrize(
    "text",
    [
        "not json{",
        json.dumps(dict(PAGE_STATUS, state="ok")),
        json.dumps(
            {key: value for key, value in PAGE_STATUS.items() if key != "started_at"}
        ),
        json.dumps(dict(PAGE_STATUS, schema_version="1.1")),
    ],
)
def test_contract_worker_status_parse_rejects_bad_status(text):
    with pytest.raises(ContractError):
        WorkerStatus.parse(text, PAGE_STATUS["job_id"])


def test_contract_worker_status_parse_names_both_job_ids_on_mismatch():
    with pytest.raises(ContractError) as exc_info:
        WorkerStatus.parse(json.dumps(PAGE_STATUS), "other-job")

    message = str(exc_info.value)
    assert PAGE_STATUS["job_id"] in message
    assert "other-job" in message
