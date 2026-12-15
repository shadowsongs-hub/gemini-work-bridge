# Python API

Use `build_drive_client` when calling the bridge directly from Python code
(schedulers such as Airflow should call the [CLI](cli-reference.md) instead so
they rely on the frozen exit codes).

```python
from gemini_work_bridge import (
    DriveConfig,
    ExpectedOutput,
    JobInput,
    JobSpec,
    build_drive_client,
)

config = DriveConfig(
    credentials_path="~/.config/gemini-bridge/credentials.json",
    root_folder_name="gemini-bridge",  # Drive folder under My Drive
    recipient="you+gemini-bridge@gmail.com",  # needed to wake the worker
)
client = build_drive_client(config)  # wake=True by default

spec = JobSpec(
    job_id="20261214-eval-grading-00000000",
    task_type="eval-grading",
    prompt="Grade each row against its reference. ...",
    inputs=[JobInput(path="data/answers.jsonl")],
    expected_outputs=[ExpectedOutput(name="grades.jsonl", format="jsonl")],
    timeout_minutes=15,
)
client.submit(spec, "examples/eval-grading/data")  # stages data, then spec.json
client.wake(spec.job_id)  # Gmail ping to the recipient

job_status = client.status(spec.job_id)  # queued | running | ok | error | not_found
if job_status.finished:
    result = client.fetch(spec.job_id, "out/")  # JobResult; writes outputs locally
    print(result.status, result.summary, result.metrics)
elif job_status.state == "running":
    # the worker claimed the job; started_at and age_seconds say how long ago
    print("running for", job_status.age_seconds, "s on", job_status.worker)
elif job_status.state == "queued":
    print("not claimed yet")
```

`build_drive_client(config, wake=False)` builds a client that never sends wake
emails (useful for `status`, `fetch` and `cleanup`).

## Writing JSONL inputs

To serialize Python records into a JSONL data file before submitting:

```python
from gemini_work_bridge import write_jsonl

write_jsonl(
    [{"id": "q1", "question": "...", "reference": "...", "candidate": "..."}],
    "data/answers.jsonl",
)
```
