# Calling the bridge from Airflow

Airflow calls the bridge through the CLI only — `BashOperator` to `submit`,
`BashSensor` to poll `status`, `BashOperator` to `fetch` — so every caller uses
the same interface and the same exit-code contract as the CLI. The codes are
frozen (see [AGENTS.md](../AGENTS.md#wire-compatibility-rule)): `3` is the only
"not finished yet" code (pass it as `BashSensor(retry_exit_code=3)`), and `4`
(job not found) is a failure, which is what you want in a sensor.

## Credentials

Pass the credentials as the `authorized_user` JSON text, not as a file: put the
JSON in the `password` field of an Airflow connection named `gemini_bridge_drive`
and render it into `GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON`, the env-var twin of
`--credentials` / `--credentials-json` (exactly one of the two forms is used).
The CLI never prints, logs or echoes the credential value, including on a parse
error. Confirm the Airflow secrets masker hides it in the rendered template and
the task logs: a connection's `password` field is masked, but a value pulled from
`extra` is only masked when Airflow recognises the key as sensitive (for example
`password`, `secret` or `api_key`), so check the rendered template before you
trust it.

## Example DAG

The example below is illustrative, not a packaged DAG. It needs `jq` on the
worker; the JSON `submit` prints is the XCom value, and `jq` reads the `job_id`
back out of it. `env` is a templated field on `BashOperator`/`BashSensor`, and
`append_env=True` keeps the worker's own `PATH` so `gemini-work-bridge` resolves.

```python
from airflow import DAG
from airflow.providers.standard.operators.bash import BashOperator
from airflow.providers.standard.sensors.bash import BashSensor
from pendulum import datetime

BRIDGE_ENV = {
    # the connection's password field holds the authorized_user JSON text
    "GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON": "{{ conn.gemini_bridge_drive.password }}",
    "GEMINI_BRIDGE_WAKE_RECIPIENT": "{{ conn.gemini_bridge_drive.login }}",
}

with DAG(
    "gemini_bridge_grading",
    start_date=datetime(2026, 1, 1),
    schedule=None,
    catchup=False,
) as dag:
    submit = BashOperator(
        task_id="submit",
        bash_command=(
            "gemini-work-bridge submit "
            "--data-dir /opt/data/eval-grading "
            "--task-type eval-grading "
            "--prompt-file /opt/data/eval-grading/prompt.md "
            "--expected-output grades.jsonl:jsonl"
        ),
        env=BRIDGE_ENV,
        append_env=True,
    )

    wait_for_result = BashSensor(
        task_id="wait_for_result",
        bash_command=(
            # re-wake a job still queued 20 minutes after its last wake
            # (a worker drops wakes for about 15-20 minutes after a run)
            "gemini-work-bridge status --rewake-after-minutes 20 --max-wakes 3 "
            # the last stdout line of submit is the XCom value
            '"$(jq -r .job_id <<< \'{{ ti.xcom_pull(task_ids="submit") }}\')"'
        ),
        mode="reschedule",
        retry_exit_code=3,  # queued or running: keep waiting
        env=BRIDGE_ENV,
        append_env=True,
    )

    fetch = BashOperator(
        task_id="fetch",
        bash_command=(
            "gemini-work-bridge fetch "
            "--out /opt/data/out "
            '"$(jq -r .job_id <<< \'{{ ti.xcom_pull(task_ids="submit") }}\')"'
        ),
        env=BRIDGE_ENV,
        append_env=True,
    )

    submit >> wait_for_result >> fetch
```

BashSensor treats exit code 4 (job not found) as a failure and stops the DAG,
which is correct for Airflow: a job that was cleaned up or never submitted will
not appear later. Airflow is not installed in this repository, so the example is
documented, not tested; see [live-smoke-test.md](live-smoke-test.md) for the
manual CLI walk (including the pending code → 0 sequence).

## Serializing runs on a worker

`max_active_runs=1` on a DAG keeps that DAG from overlapping itself. An Airflow
pool on `submit` does not serialize jobs, because its slot frees as soon as
`submit` returns. When two DAGs share a worker, a dropped wake is recovered by
the re-wake above: each job finishes later instead of being lost. To run jobs in
parallel, give each worker its own DAG with its own wake alias, as
[worker-pool.md](worker-pool.md) describes.
