# gemini-work-bridge

[![CI](https://github.com/shadowsongs-hub/gemini-work-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/shadowsongs-hub/gemini-work-bridge/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Delegate offline analytical and research jobs from your CLI, coding agent, or
scheduler to your Gemini app — Google Drive for data, Gmail-triggered Gemini
Spark as the worker.

Not affiliated with Google. See [docs/usage-and-terms.md](docs/usage-and-terms.md).

![Architecture: callers stage a job in Google Drive, a Gmail wake fires the Gemini Spark task, and the caller fetches the result](docs/diagrams/architecture.svg)

## When to use

| Use it when | Do not use it when |
|---|---|
| The job is offline, batch-shaped analytical or research work | You need an interactive or sub-minute answer |
| A latency of minutes is fine | You need guaranteed throughput or an SLA |
| The data may be sent to your Gemini app | The data is regulated or not cleared for the LLM |
| You already use a Google account with the Gemini app | You want to share one account's workers across people (each user brings their own credentials) |
| | You need the paid Gemini API's controls |

## Caveats & Stability

> [!WARNING]
> **Pre-1.0.** The package is `Development Status :: 3 - Alpha`; the CLI and the
> Python API may change between releases.
>
> - Spark trigger timing is approximate: a wake can be dropped while a worker is
>   busy or in its cooldown, and the caller recovers it with a re-wake.
> - A worker runs one job at a time, with an observed ~20-minute cooldown between
>   runs (see [docs/worker-pool.md](docs/worker-pool.md)).
> - The Gemini app and Spark can change without notice.
> - The wire contract is frozen at schema `1.0` (see
>   [Wire compatibility](#wire-compatibility)).

## Install

From git, pinned to a release tag:

```bash
uv tool install git+https://github.com/shadowsongs-hub/gemini-work-bridge@gemini-work-bridge-v<version>
```

With `pipx`:

```bash
pipx install git+https://github.com/shadowsongs-hub/gemini-work-bridge@gemini-work-bridge-v<version>
```

Not on PyPI yet. Once it is, `pip install gemini-work-bridge`.

From a checkout, for development:

```bash
uv sync --group dev
uv run gemini-work-bridge --help
```

## Quickstart

Google Cloud setup and credential minting are in
[docs/setup-guide.md](docs/setup-guide.md); the short version is:

### 1. Create the credentials

Create a **Desktop app** OAuth client in the Google Cloud console for the Google
account that owns the Drive folder and the Spark task, then complete the consent
flow for a user token. Save the resulting `authorized_user` JSON where only you
can read it (for example `~/.config/gemini-bridge/credentials.json`,
`chmod 600`). See [docs/setup-guide.md](docs/setup-guide.md) for the copyable
minting script.

### 2. Set the environment variables

```bash
export GEMINI_BRIDGE_GOOGLE_CREDENTIALS="$HOME/.config/gemini-bridge/credentials.json"
export GEMINI_BRIDGE_WAKE_RECIPIENT="you+gemini-bridge@gmail.com"
```

The recipient is an alias on your own mailbox, so the wake message arrives in
the same account the Spark task watches. There is no built-in default.

If a scheduler holds the credentials (Airflow, see below), set
`GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON` to the JSON text itself instead of
setting the path variable. Pass exactly one of the two forms; both or neither is
a usage error (exit 2).

### 3. Set up the Spark Gmail monitor

Create a scheduled Gemini Spark task whose trigger filter is

```
to:<your alias> subject:"[gemini-bridge] job:"
```

and give it the standing prompt from
[docs/spark-monitor-prompt.md](docs/spark-monitor-prompt.md). The Gemini app
sets a Gmail trigger only through chat, so create the task in a chat; that page
has the message to send. The task reads the `spec.json` the CLI wrote and writes
the outputs and `result.json` back.

### 4. Submit a job and read it

```bash
uv run gemini-work-bridge --recipient "$GEMINI_BRIDGE_WAKE_RECIPIENT" submit \
  --data-dir examples/eval-grading/data \
  --task-type eval-grading \
  --prompt-file examples/eval-grading/prompt.md \
  --expected-output grades.jsonl:jsonl

uv run gemini-work-bridge status <job_id>
uv run gemini-work-bridge fetch <job_id> --out out/
```

![CLI walkthrough: check, submit, three status polls (queued, running, ok) and fetch on the eval-grading example](docs/diagrams/cli-walkthrough.svg)

![Completed eval-grading run in the Gemini app showing Drive links to status.json, grades.jsonl and result.json alongside the saved worker prompt](docs/images/example-spark-run.png)

A live run usually finishes within a minute. See
[docs/live-smoke-test.md](docs/live-smoke-test.md) for the full walk-through and
[docs/setup-guide.md](docs/setup-guide.md) for the Google Cloud side.

## How it works

![Job sequence: the caller uploads to Drive, wakes Gmail, the Spark task reads and writes back, the caller polls and fetches](docs/diagrams/sequence.svg)

The CLI stages job data and a `spec.json` into Drive, wakes the worker with a
Gmail message, and reads the `result.json` the worker writes back.

`spec.json` and `result.json` are both written last, so a reader that sees them
sees a complete job. The layout and the subject are a frozen wire contract (see
[Wire compatibility](#wire-compatibility)).

## CLI

Group options (`--credentials`, `--credentials-json`, `--recipient`,
`--root-folder-id`, `--root-folder-name`) come **before** the command name. They
apply to every command. `submit` and `wake` send the wake ping, and so does `status --rewake-after-minutes` when it re-wakes a job.

```
gemini-work-bridge [--credentials PATH | --credentials-json TEXT] [--recipient EMAIL] [--root-folder-id ID] [--root-folder-name NAME] COMMAND ...

gemini-work-bridge submit   --data-dir DIR --task-type TASK (--prompt TEXT | --prompt-file FILE)
                            [--expected-output NAME:FORMAT ...] [--job-id ID]
                            [--timeout-minutes N] [--no-wake] [--skip-check NAME ...]
gemini-work-bridge check    --data-dir DIR (--prompt TEXT | --prompt-file FILE)
                            [--expected-output NAME:FORMAT ...] [--skip-check NAME ...]
gemini-work-bridge pack     --src PATH ... --out DIR [--source-label L] [--window W]
                            [--skip-check NAME ...]
gemini-work-bridge status   JOB_ID [--rewake-after-minutes N [--max-wakes M]]
gemini-work-bridge wait     JOB_ID [--poll-seconds N] [--timeout-minutes N]
                            [--rewake-after-minutes N [--max-wakes M]]
                            [--fetch --out DIR [--cleanup]]
gemini-work-bridge wake     JOB_ID
gemini-work-bridge fetch    JOB_ID --out DIR [--cleanup]
gemini-work-bridge cleanup  JOB_ID
gemini-work-bridge gc       [--older-than-days N]
```

```bash
# the recipient is a group option, so it goes before `submit`
gemini-work-bridge --recipient you+gemini-bridge@gmail.com submit --data-dir DIR --task-type TASK --prompt-file PROMPT
```

`submit` wakes the worker by Gmail. There is no built-in recipient: pass
`--recipient`, or set `GEMINI_BRIDGE_WAKE_RECIPIENT`. Without either, `submit`
is a usage error (exit 2) unless you pass `--no-wake`.

`check` dry-runs the same bundle checks `submit` runs before it uploads
anything, and needs no credentials. The five checks are:

- `unique-names` — file basenames are unique after flattening and case folding;
- `manifest` — a `manifest.csv` or `*_manifest.csv` describes the files it
  names. A manifest scopes the sibling folder named by its stem
  (`transcripts_manifest.csv` → `transcripts/`), else its own folder, not
  recursive. With a `name`/`file`/`path` column it reports each listed name with
  no file (`missing`) and each scope file no name lists (`unlisted`); with no
  name column it checks the data row count against the scope file count;
- `size` — the bundle is under 100 MB;
- `secrets` — no GitHub token, `sk-` key, AWS key, private key block or OAuth
  refresh token appears in the data files or the prompt; a private key needs a
  `-----BEGIN ... PRIVATE KEY-----` header followed by at least 64 base64 body
  characters, so a quoted placeholder is not a finding; a finding names the
  file and the line, never the matched text;
- `outputs-named` — the prompt names each `--expected-output` file.

A failed check prints one JSON object with `checks`, `failures` and `waived` and
exits 1. `--skip-check NAME` (repeatable) waives one named check; the `waived`
list records it. `submit` prints the same `waived` list on success.

`pack` turns raw files into a flat `--out` data folder and needs no credentials:
it copies every regular file under each `--src` to a deterministic unique name
(a colliding basename becomes its source path joined with `__`, then `__2`, ...),
writes `manifest.csv` (`name,source,window,size_bytes`), and runs the
`unique-names`, `manifest`, `size` and `secrets` checks (not `outputs-named`).
`--out` must not exist or must be empty. It prints one bounded JSON summary
holding `state`, `out`, `manifest`, `files_total`, `total_bytes`, `checks`,
`failures`, `waived`, `files` (at most 200, sorted by name) and
`files_truncated`; each file entry carries `name`, `source`, `size_bytes`,
`kind`, `line_count` and a compact preview (CSV columns, JSONL keys, enum values
for fields with 1 to 8 distinct values, and up to 3 truncated sample lines).
Previews stop at 32 KiB (`preview_omitted: true`), and `enums` and `samples` are
omitted whenever the `secrets` check is not `pass`. It exits 0 on pass, 1 on a
failed check or input error, and 2 on a usage error. `--skip-check` accepts only
those four check names.

`status`, `wait` and `fetch` print one JSON object and tell a missing job from a
finished or unfinished one:

| State | Meaning |
|---|---|
| `not_found` | no `inbox/<job_id>/spec.json` — the job was never submitted or was cleaned up |
| `queued` | staged (`spec.json` present) but the worker has not claimed it yet |
| `running` | the worker wrote `outbox/<job_id>/status.json` (the claim) but `result.json` is not written yet |
| `ok` / `error` | `result.json` is present and parsed; `result.json` is the commit marker |

Exit codes:

| Code | Meaning |
|---|---|
| 0 | ok result (`status`/`wait`/`fetch`), a passing `check`/`pack`, or a successful `submit`/`wake`/`cleanup`/`gc` |
| 1 | error result, a failed bundle check (`check`/`pack`), a `wake` of a finished job, or a transport/contract failure |
| 2 | usage error (click) |
| 3 | `queued` or `running`: `status`, or `wait` at its timeout (poll until the exit code is no longer 3) |
| 4 | job not found (`status`/`wait`/`fetch`/`wake`) |

Every command prints exactly one JSON object on its last stdout line, so a
scheduler can pick up `job_id`, `state` and paths from it; log lines and error
text go to stderr. A transport or contract failure prints
`{"state": "error", "error": "<message>"}` (plus `job_id` when known) and exits 1.

`fetch` also exits 1 when a job's `result.json` is `ok` but a name in its
`spec.json` `expected_outputs` is missing after the pull; that JSON object adds a
`missing_outputs` list of the absent file names.

`wait` polls every `--poll-seconds` (default 20) until the job is `ok`, `error`
or `not_found`, or until `--timeout-minutes` (default 30) passes. It accepts the
same `--rewake-after-minutes` / `--max-wakes` as `status` and prints one log line
per poll on stderr. The JSON object holds the `status` fields plus `polls`,
`waited_seconds`, `timed_out`, and with re-wake on `rewakes` and `wakes`. Exit
codes: 0 `ok`, 1 `error` or a transport failure, 3 still `queued`/`running` at
the deadline, 4 `not_found`. With `--fetch --out DIR` (use a new or empty folder)
an `ok` job's outputs are pulled in the same call, and `--cleanup` removes the
job after a good fetch. The object adds `local_dir`, `result_path`, `outputs`
(up to 100 entries of `name`, `path`, `size_bytes`, never file bodies),
`outputs_total` and `outputs_truncated`.

### Zero-read agent workflow

An agent can prepare, submit and collect a job without reading a raw file:

1. `gemini-work-bridge pack --src RAW_DIR --out DATA_DIR` flattens the sources,
   writes `manifest.csv`, runs the offline checks and prints the bounded schema
   summary (columns, enum values, sample lines, line counts).
2. Write the job brief from that summary alone: the data dictionary comes from
   the summary, not from opening the raw files.
3. `gemini-work-bridge check --data-dir DATA_DIR --prompt-file brief.md ...` to
   confirm the bundle and named outputs pass.
4. `gemini-work-bridge submit --data-dir DATA_DIR --task-type TASK
   --prompt-file brief.md ...` to stage and wake the worker.
5. `gemini-work-bridge wait JOB_ID --fetch --out OUT` to wait for the result and
   pull the outputs in one call; read `result_path` for the metrics.

### Lost wakes and re-waking

A Spark worker runs one job at a time and **drops** a wake that arrives while it
is busy, and a wake that arrives during its ~20-minute cooldown after a run.
Treat a worker as able to start about one job per 20 minutes. The measured
numbers behind that rule are in [docs/worker-pool.md](docs/worker-pool.md).
Recovery is on the caller side:

- Every wake is appended to a caller-owned log, `inbox/<job_id>/wakes.json`.
  The worker never reads it, and `cleanup` and `gc` remove it with the job.
- `gemini-work-bridge wake JOB_ID` re-sends the wake for a job that is `queued`
  or `running`. It exits 0 with the new `wakes` count, 4 for a missing job, and
  1 for a finished one.
- `status --rewake-after-minutes N` re-sends the wake when the job is still
  `queued` N minutes after its last recorded wake. It stops once the log holds
  `--max-wakes` wakes (default 3; the first wake from `submit` counts). A job
  with no log, staged by `--no-wake` or an older client, is re-woken at once.
  The JSON adds `rewoken` and `wakes`; the exit codes do not change. A `running`
  job is never re-woken.
- Send one job per worker at a time. A second worker with its own wake alias
  lets you run independent workloads side by side (see "Several workers" below
  and [docs/worker-pool.md](docs/worker-pool.md)).

### Several workers

A second Spark task lets you keep independent workloads or models apart — for
example one task per job type or per model. Each worker has its own wake alias
and they all share the Drive root. It is not a way to exceed the limits of your
Google plan; see [docs/usage-and-terms.md](docs/usage-and-terms.md).

To add a worker:

1. Create another Spark task with the same standing prompt and the same Drive
   root, and give it its own alias in the trigger filter, for example
   `to:you+gemini-bridge-w2@gmail.com subject:"[gemini-bridge] job:"`. The Gemini
   app sets a Gmail trigger only through chat, so ask for the task in a chat; the
   setup message is in [docs/spark-monitor-prompt.md](docs/spark-monitor-prompt.md).
2. Send a job to that worker with `--recipient you+gemini-bridge-w2@gmail.com`.
   Every worker shares the Drive root, so `status`, `fetch` and `cleanup` work
   the same whichever worker ran the job. While a job runs, its `worker` field
   names the task that claimed it.

The bridge has no scheduler: the caller picks the worker for each job. Rotate
through the aliases and skip any worker that has a job queued or running, or
whose last job ended less than 20 minutes ago. If a wake is still dropped,
`status --rewake-after-minutes 20` recovers the job; a re-wake goes to the
recipient of that call, so repeat the job's `--recipient`:

```bash
gemini-work-bridge --recipient you+gemini-bridge-w2@gmail.com \
  status JOB_ID --rewake-after-minutes 20
```

Full setup, naming, the measured limits, a capacity estimate and how to retire a
worker are in [docs/worker-pool.md](docs/worker-pool.md).

## Airflow

Airflow calls the bridge through the CLI only — `BashOperator` to `submit`,
`BashSensor` to poll `status`, `BashOperator` to `fetch` — so every caller uses
the same interface and the same exit-code contract as above. The credential
handling, a full DAG example and the sensor notes are in
[docs/airflow.md](docs/airflow.md).

## Python API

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
    root_folder_name="gemini-bridge",  # the Drive folder under My Drive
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
    result = client.fetch(spec.job_id, "out/")  # a JobResult; writes outputs locally
    print(result.status, result.summary, result.metrics)
elif job_status.state == "running":
    # the worker claimed the job; started_at and age_seconds say how long ago
    print("running for", job_status.age_seconds, "s on", job_status.worker)
elif job_status.state == "queued":
    print("not claimed yet")
```

`build_drive_client(config, wake=False)` builds a client that never wakes (for
`status`, `fetch` and `cleanup`). To build a data file from Python records, use
`write_jsonl`:

```python
from gemini_work_bridge import write_jsonl

write_jsonl(
    [{"id": "q1", "question": "...", "reference": "...", "candidate": "..."}],
    "data/answers.jsonl",
)
```

## Environment variables

| Variable | Used by | Meaning |
|---|---|---|
| `GEMINI_BRIDGE_GOOGLE_CREDENTIALS` | all | path to the `authorized_user` OAuth JSON |
| `GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON` | all | the `authorized_user` OAuth JSON text itself, for scheduler secrets (never printed; use exactly one of the two credential forms) |
| `GEMINI_BRIDGE_DRIVE_ROOT_ID` | all | Drive folder id of the bridge root (optional; resolve by name otherwise) |
| `GEMINI_BRIDGE_DRIVE_ROOT_NAME` | all | bridge root folder name under My Drive (default `gemini-bridge`) |
| `GEMINI_BRIDGE_WAKE_RECIPIENT` | `submit` | Gmail address for the wake ping (an alias such as `you+gemini-bridge@gmail.com` works) |

<details>
<summary>Legacy transports (SSH, SMTP)</summary>

The SSH transport and the SMTP wake are kept for backward compatibility. The
Drive transport and the Gmail wake are the default and need none of these.

| Variable | Used by | Meaning |
|---|---|---|
| `GEMINI_BRIDGE_SSH_HOST` / `_USER` | `SshTransport` | ssh target when using the ssh transport |
| `GEMINI_BRIDGE_SSH_PORT` / `_KEY_FILE` / `_KNOWN_HOSTS_FILE` | `SshTransport` | optional ssh settings |
| `GEMINI_BRIDGE_REMOTE_ROOT` | `SshTransport` | remote root (default `~/gemini-bridge`) |
| `GEMINI_BRIDGE_SMTP_HOST` / `_PORT` / `_USER` / `_PASSWORD` / `_RECIPIENT` | `send_wake` | SMTP wake settings |

</details>

## Wire compatibility

`spec.json` / `result.json` use schema `1.0`, the wake subject is
`[gemini-bridge] job:<job_id>`, and the Drive layout is
`<root>/inbox/<job_id>/{data/*, spec.json last}` and
`<root>/outbox/<job_id>/{outputs, result.json last}`. They do not change, so
existing workers keep working. `outbox/<job_id>/status.json` (the worker's claim)
and `inbox/<job_id>/wakes.json` (the caller's wake log, which the worker never
reads) are additive files inside schema `1.0`.

## Docs and examples

- [docs/setup-guide.md](docs/setup-guide.md) — Google Cloud setup, the
  credentials minting script, the Spark task and a first run.
- [docs/usage-and-terms.md](docs/usage-and-terms.md) — how the package uses
  Google's services, and what is your responsibility.
- [docs/spark-monitor-prompt.md](docs/spark-monitor-prompt.md) — the Spark Gmail
  monitor setup and the copyable worker prompt.
- [docs/worker-pool.md](docs/worker-pool.md) — set up a pool of workers, add a
  worker, send jobs across the pool and retire a worker.
- [docs/airflow.md](docs/airflow.md) — call the bridge from an Airflow DAG.
- [docs/live-smoke-test.md](docs/live-smoke-test.md) — a manual end-to-end test
  (never run in CI).
- [examples/eval-grading/](examples/eval-grading/) — a JSONL grading job you can
  run with the CLI.
- [skills/gemini-bridge-job/](skills/gemini-bridge-job/) — an agent skill for
  preparing a job: the self-contained brief, the bundle rules, the pre-submit
  checks and how to verify the result. Copy it into your agent's skills folder.

## Contributing, security, conduct and license

- Contributions: [CONTRIBUTING.md](CONTRIBUTING.md).
- Security reports: [SECURITY.md](SECURITY.md).
- Code of conduct: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
- License: MIT, see [LICENSE](LICENSE).
