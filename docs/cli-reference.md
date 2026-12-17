# CLI reference

Every command prints exactly one JSON object on its last stdout line, so agents
and batch orchestrators can parse `job_id`, `state` and paths directly; log
lines and error text go to stderr.

## Synopsis

Group options (`--credentials`, `--credentials-json`, `--recipient`,
`--root-folder-id`, `--root-folder-name`) can be placed **before** the command
name or supplied via environment variables. Commands that send Gmail wakes
(`submit`, `wake`, `status`, `wait`) also accept `--recipient` directly.

```text
gemini-work-bridge [--credentials PATH | --credentials-json TEXT] [--recipient EMAIL] [--root-folder-id ID] [--root-folder-name NAME] COMMAND ...

gemini-work-bridge submit   --data-dir DIR (--prompt TEXT | --prompt-file FILE)
                            [--expected-output NAME:FORMAT ...] [--job-id ID]
                            [--task-type LABEL] [--timeout-minutes N]
                            [--recipient EMAIL] [--no-wake] [--skip-check NAME ...]
gemini-work-bridge check    --data-dir DIR (--prompt TEXT | --prompt-file FILE)
                            [--expected-output NAME:FORMAT ...] [--skip-check NAME ...]
gemini-work-bridge pack     --src PATH ... --out DIR [--source-label L] [--window W]
                            [--skip-check NAME ...]
gemini-work-bridge status   JOB_ID [--rewake-after-minutes N [--max-wakes M]] [--recipient EMAIL]
gemini-work-bridge wait     JOB_ID [--poll-seconds N] [--timeout-minutes N]
                            [--rewake-after-minutes N [--max-wakes M]] [--recipient EMAIL]
                            [--out DIR [--cleanup]]
gemini-work-bridge wake     JOB_ID [--recipient EMAIL]
gemini-work-bridge fetch    JOB_ID --out DIR [--cleanup]
gemini-work-bridge cleanup  JOB_ID
gemini-work-bridge gc       [--older-than-days N]
gemini-work-bridge workers  [--workers ALIAS ...] [--cooldown-minutes N] [--pick]
```

```bash
# Override the default GEMINI_BRIDGE_WAKE_RECIPIENT for a specific worker
gemini-work-bridge submit \
  --recipient you+gemini-bridge@gmail.com \
  --data-dir DIR --prompt-file PROMPT
```

`submit` wakes the worker by Gmail. There is no built-in recipient: pass
`--recipient`, or set `GEMINI_BRIDGE_WAKE_RECIPIENT`. Without either, `submit`
exits 2 unless `--no-wake` is passed. `--task-type` is optional (default `job`)
and only sets the label written to `spec.json` and the default auto-generated
`job_id` slug (`YYYYMMDD-<task_type>-<8hex>`).

## Pre-upload checks (`check`)

`check` dry-runs the same bundle checks `submit` runs before uploading anything,
and needs no credentials:

- `unique-names` — file basenames are unique after flattening and case folding;
- `manifest` — a `manifest.csv` or `*_manifest.csv` matches the files in its
  scope (sibling folder named by its stem, e.g. `transcripts_manifest.csv` →
  `transcripts/`, else its own folder, non-recursive). With a `name`/`file`/`path`
  column it reports `missing` and `unlisted` files; without one it checks data
  row count against file count;
- `size` — the bundle is under 100 MB;
- `secrets` — scans data files and prompt for GitHub tokens, `sk-` keys, AWS
  keys, private key blocks (header + ≥64 base64 body chars, ignoring quoted
  placeholders), and OAuth refresh tokens; findings report file and line, never
  the matched text;
- `outputs-named` — the prompt names each `--expected-output` file.

A failed check prints one JSON object with `checks`, `failures` and `waived` and
exits 1. `--skip-check NAME` (repeatable) waives a named check and records it in
`waived`.

## Packing raw files (`pack`)

`pack` turns raw files into a flat `--out` data folder and needs no credentials:
it copies every regular file under each `--src` to a deterministic unique name
(colliding basenames become `<source_path>` joined with `__`, then `__2`, ...),
writes `manifest.csv` (`name,source,window,size_bytes`), and runs `unique-names`,
`manifest`, `size` and `secrets` (not `outputs-named`).

`--out` must not exist or must be empty. `pack` prints one bounded JSON summary
holding `state`, `out`, `manifest`, `files_total`, `total_bytes`, `checks`,
`failures`, `waived`, `files` (up to 200, sorted by name) and `files_truncated`.
Each file entry carries `name`, `source`, `size_bytes`, `kind`, `line_count` and
a compact preview (CSV columns, JSONL keys, enum values for fields with 1–8
distinct values, and up to 3 truncated sample lines). Previews stop at 32 KiB
(`preview_omitted: true`), and `enums` / `samples` are omitted whenever `secrets`
is not `pass`.

## States and exit codes

`status`, `wait` and `fetch` report one of five states:

| State | Meaning |
|---|---|
| `not_found` | no `inbox/<job_id>/spec.json` — never submitted or already cleaned up |
| `queued` | staged (`spec.json` present) but not claimed by the worker yet |
| `running` | worker wrote `outbox/<job_id>/status.json` (claim) but not `result.json` yet |
| `ok` / `error` | `result.json` is present and parsed (`result.json` is the commit marker) |

Frozen exit codes:

| Code | Meaning |
|---|---|
| `0` | `ok` result (`status`/`wait`/`fetch`), passing `check`/`pack`, or successful `submit`/`wake`/`cleanup`/`gc` |
| `1` | `error` result, failed bundle check (`check`/`pack`), `wake` of a finished job, missing expected output on `fetch`, or transport/contract failure |
| `2` | usage error (click) |
| `3` | `queued` or `running` (`status`, or `wait` reaching its timeout — poll until exit code is no longer `3`); `workers --pick` when no worker is ready |
| `4` | job not found (`status`/`wait`/`fetch`/`wake`) |

A transport or contract failure prints `{"state": "error", "error": "<message>"}`
(plus `job_id` when known) and exits 1. `fetch` exits 1 with `missing_outputs`
if `result.json` is `ok` but an expected output from `spec.json` is missing.

## Polling and fetching (`wait`)

`wait` polls every `--poll-seconds` (default 20) until the job is `ok`, `error`
or `not_found`, or until `--timeout-minutes` (default 30) passes. It accepts
`--rewake-after-minutes` / `--max-wakes` and logs one progress line per poll to
stderr. With `--out DIR` (a new or empty directory; `--fetch` is implied and
still accepted as an explicit flag), an `ok` job's
outputs are pulled in the same call (`--cleanup` deletes the Drive folders after
a successful fetch) and the JSON adds `local_dir`, `result_path`, `outputs` (up
to 100 metadata entries, never file bodies), `outputs_total` and
`outputs_truncated`.

## Zero-read agent workflow

An agent can prepare, submit and collect a job without opening raw data files:

1. `gemini-work-bridge pack --src RAW_DIR --out DATA_DIR` — flattens sources,
   writes `manifest.csv`, checks for secrets, and prints a bounded schema summary.
2. Write the job brief from that summary alone.
3. `gemini-work-bridge check --data-dir DATA_DIR --prompt-file brief.md ...`
4. `gemini-work-bridge submit --data-dir DATA_DIR --prompt-file brief.md ...`
5. `gemini-work-bridge wait JOB_ID --out OUT` — polls and pulls outputs
   in one call; read `result_path` for summary and metrics.

## Lost wakes and re-waking

A Gemini scheduled task runs one job at a time and **drops** wakes that arrive
while it is busy or during its observed ~20-minute cooldown after a run (see
[worker-pool.md](worker-pool.md)). Recovery is caller-side:

- Every wake is appended to `inbox/<job_id>/wakes.json` (caller-owned; the
  worker never reads it, and `cleanup`/`gc` remove it with the job).
- `gemini-work-bridge wake JOB_ID` re-sends the wake for a `queued` or `running`
  job (exits 0 with the new `wakes` count, 4 if missing, 1 if finished).
- `status --rewake-after-minutes N` (or `wait --rewake-after-minutes N`) re-wakes
  a `queued` job once N minutes have elapsed since its last recorded wake, up to
  `--max-wakes` (default 3; a `running` job is never re-woken).
- When using multiple workers, pass the **same** `--recipient` on every `wake`,
  `status --rewake-after-minutes` and `wait --rewake-after-minutes` call:

  ```bash
  gemini-work-bridge status JOB_ID \
    --rewake-after-minutes 20 \
    --recipient you+gemini-bridge-w2@gmail.com
  ```

## Worker occupancy (`workers`)

`workers` reports, for each worker alias, whether it is free for the next job.
It reads Drive only (the Drive transport; the SSH transport does not support
it), so it needs the same credentials as `submit`. It prints one JSON object.

```bash
# full report for two workers
gemini-work-bridge workers --workers you+gemini-bridge-w1@gmail.com,you+gemini-bridge-w2@gmail.com

# the least recently used ready worker, for a scheduler
gemini-work-bridge workers --workers w1,w2 --pick
```

| Option | Meaning |
|---|---|
| `--workers ALIAS` | Alias(es) to check, repeated or comma-separated. Without it, `GEMINI_BRIDGE_WORKERS` (comma-separated) is read, then the wake recipient (`--recipient` / `GEMINI_BRIDGE_WAKE_RECIPIENT`). With none set, every alias seen in the recent jobs is listed, sorted. |
| `--cooldown-minutes N` | Minutes a worker cools down after its last finished job. Default `20`; a negative value is a usage error (exit 2). |
| `--pick` | Print only `{"recommended_recipient": ALIAS}` for the least recently used idle worker, exit 0. When none is ready, print `{"recommended_recipient": null}` and exit 3. |

The default output holds `workers` (one record per alias),
`recommended_recipient` (the `--pick` choice, or `null`), `cooldown_minutes` and
`checked_at`:

```json
{
  "workers": [
    {"recipient": "w1", "state": "cooling_down", "worker": "scheduled-task-1",
     "active_job_id": null, "last_job_id": "20261217-retro-0042",
     "last_finished_at": "2026-12-17T10:00:00+00:00",
     "cooldown_remaining_seconds": 472, "ready_at": "2026-12-17T10:20:00+00:00"},
    {"recipient": "w2", "state": "idle", "worker": null, "active_job_id": null,
     "last_job_id": null, "last_finished_at": null,
     "cooldown_remaining_seconds": 0, "ready_at": null}
  ],
  "recommended_recipient": "w2",
  "cooldown_minutes": 20,
  "checked_at": "2026-12-17T10:12:08+00:00"
}
```

Each worker has one state. Precedence is `running` > `queued` > `cooling_down` > `idle`:

| State | Meaning |
|---|---|
| `running` | an active job: `status.json` present, no `result.json`, last activity within 120 minutes |
| `queued` | a job woken within 120 minutes, with no `status.json` and no `result.json` |
| `cooling_down` | the latest `result.json` is less than `cooldown` old; `cooldown_remaining_seconds` counts down |
| `idle` | ready: the latest finished job is at least `cooldown` old, or no finished job is known |

How the state is inferred, from Drive alone:

- A job belongs to the alias of its latest wake in `inbox/<job_id>/wakes.json`
  that names one. Logs from before the `recipients` list, or with a misaligned
  one, name no alias, so their jobs are not counted.
- Only jobs created in the last 24 hours are read.
- A `running` or `queued` job whose last activity is older than 120 minutes no
  longer counts, so a crashed run frees its worker.
- A finish time is the modification time of `result.json`. `ready_at` is that
  time plus the cooldown.

**Limit: a run started outside Drive is not visible.** A Gemini or Spark run
started by hand, or from anywhere other than a wake the bridge sent, leaves no
job folder. `workers` reports its worker as free. Do not start such a run on a
worker that the pool may pick.

Other limits: there is no lock, so two callers that check at the same moment
can pick the same worker; and `--pick` exits 3 only for "no worker ready now".

## Environment variables

| Variable | Used by | Meaning |
|---|---|---|
| `GEMINI_BRIDGE_GOOGLE_CREDENTIALS` | all | path to the `authorized_user` OAuth JSON |
| `GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON` | all | the `authorized_user` OAuth JSON text itself, for scheduler secrets (never printed; use exactly one of the two credential forms) |
| `GEMINI_BRIDGE_DRIVE_ROOT_ID` | all | Drive folder id of the bridge root (optional; resolve by name otherwise) |
| `GEMINI_BRIDGE_DRIVE_ROOT_NAME` | all | bridge root folder name under My Drive (default `gemini-bridge`) |
| `GEMINI_BRIDGE_WAKE_RECIPIENT` | `submit`, `wake`, re-wake | Gmail address for the wake ping (an alias such as `you+gemini-bridge@gmail.com` works) |
| `GEMINI_BRIDGE_WORKERS` | `workers` | comma-separated worker aliases to check when `--workers` is not given |

<details>
<summary>Legacy transports (SSH, SMTP)</summary>

The SSH transport and SMTP wake are kept for backward compatibility. The Drive
transport and Gmail wake are the default and need none of these.

| Variable | Used by | Meaning |
|---|---|---|
| `GEMINI_BRIDGE_SSH_HOST` / `_USER` | `SshTransport` | ssh target when using the ssh transport |
| `GEMINI_BRIDGE_SSH_PORT` / `_KEY_FILE` / `_KNOWN_HOSTS_FILE` | `SshTransport` | optional ssh settings |
| `GEMINI_BRIDGE_REMOTE_ROOT` | `SshTransport` | remote root (default `~/gemini-bridge`) |
| `GEMINI_BRIDGE_SMTP_HOST` / `_PORT` / `_USER` / `_PASSWORD` / `_RECIPIENT` | `send_wake` | SMTP wake settings |

</details>

## Wire compatibility

`spec.json` and `result.json` use schema `1.0`, the wake subject is
`[gemini-bridge] job:<job_id>`, and the Drive layout is
`<root>/inbox/<job_id>/{data/*, spec.json last}` and
`<root>/outbox/<job_id>/{outputs, result.json last}`. They are frozen so
existing workers keep working. `outbox/<job_id>/status.json` (worker claim) and
`inbox/<job_id>/wakes.json` (caller wake log) are additive files inside schema
`1.0`.
