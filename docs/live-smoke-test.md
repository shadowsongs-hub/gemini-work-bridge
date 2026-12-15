# Live smoke test

A manual end-to-end test of the bridge against a real Google account and a real
Gemini scheduled task. It is **never run in CI**: it needs credentials, a live
scheduled task and a network round trip through Google. Unit tests use in-memory fakes instead.

Run it after a change that touches the Wire contract, the Drive layout or the
worker prompt, and before a release that changes those things.

## Prerequisites

- The package installed (`uv tool install
  git+https://github.com/shadowsongs-hub/gemini-work-bridge@gemini-work-bridge-v<version>`,
  or a checkout with `uv sync --group dev`).
- An `authorized_user` credentials JSON with the `drive` and `gmail.send`
  scopes (see the README quickstart).
- `GEMINI_BRIDGE_GOOGLE_CREDENTIALS` pointing at it, and
  `GEMINI_BRIDGE_WAKE_RECIPIENT` set to your alias.
- The Gemini scheduled task set up and turned on, following
  [worker-prompt.md](worker-prompt.md). If you use a root folder
  name other than `gemini-bridge`, use it everywhere below.

Create a small input file:

```bash
mkdir -p /tmp/gwb-smoke/data
cat > /tmp/gwb-smoke/data/sample.csv <<'CSV'
question,reference,candidate
What is the capital of France?,Paris,Lyon
What is 2 + 2?,4,4
CSV
```

## Step 1 — submit

```bash
gemini-work-bridge submit \
  --data-dir /tmp/gwb-smoke/data \
  --task-type smoke \
  --prompt "For each row, say whether candidate matches reference. Write verdicts.jsonl with one {\"question\", \"correct\"} object per row." \
  --expected-output verdicts.jsonl:jsonl
```

Expected: one JSON object, `"state": "staged"`, `"woken": true`, exit code 0.
Note the `job_id` it prints and use it in the steps below.

```json
{"job_id": "20261214-smoke-1a2b3c4d", "state": "staged", "woken": true}
```

## Step 2 — status is queued

```bash
gemini-work-bridge status <job_id>
```

Expected right after submit, before the scheduled task claims the job: `"state":
"queued"` and exit code **3**.

```json
{"job_id": "20261214-smoke-1a2b3c4d", "state": "queued", "summary": "", "error": null, "started_at": null, "updated_at": null, "worker": null, "age_seconds": null}
```

## Step 3 — status is running

When the task starts, it writes `outbox/<job_id>/status.json` to claim the job.
Run `status` again within the first minute; the scheduled task wakes quickly, so you
may see `running` on the first attempt or only on the second.

```bash
gemini-work-bridge status <job_id>
```

Expected: `"state": "running"`, a `started_at`, the task's name in `worker`,
`age_seconds` counting up, and exit code **3**.

```json
{"job_id": "20261214-smoke-1a2b3c4d", "state": "running", "summary": "", "error": null, "started_at": "2026-12-14T10:00:00+00:00", "updated_at": null, "worker": "Smoke worker", "age_seconds": 12}
```

## Step 4 — status is ok

Wait about a minute, then run `status` again. Live runs took **33 s to 57 s**
end to end, so one or two attempts are normal.

```bash
gemini-work-bridge status <job_id>
```

Expected: `"state": "ok"`, a short `summary`, `"error": null`, exit code **0**.

```json
{"job_id": "20261214-smoke-1a2b3c4d", "state": "ok", "summary": "Checked 2 rows.", "error": null, "started_at": null, "updated_at": null, "worker": null, "age_seconds": null}
```

If it is still `queued` after a couple of minutes, check the Gmail monitor
trigger filter and the root folder name; the task never fired or could not read
the spec.

## Step 5 — fetch the outputs

```bash
gemini-work-bridge fetch <job_id> --out /tmp/gwb-smoke/out
```

Expected: the parsed `result.json`, plus `local_dir`, exit code **0** (or **1**
if the worker reported `status: "error"`). The outputs are now in
`/tmp/gwb-smoke/out/`:

```bash
ls /tmp/gwb-smoke/out
# result.json  verdicts.jsonl
```

## Step 6 — a broken job shows error, not a timeout

Submit a job whose spec names an input that is not there. The simplest way is to
submit normally, then delete the staged input after `spec.json` is written:

```bash
gemini-work-bridge submit \
  --data-dir /tmp/gwb-smoke/data \
  --task-type smoke-broken \
  --prompt "Read every input and write verdicts.jsonl." \
  --expected-output verdicts.jsonl:jsonl
# note <broken_job_id>, then delete its input from Drive (or stage a job whose
# spec lists a file that was never uploaded)
gemini-work-bridge status <broken_job_id>
```

Expected: `"state": "running"` (exit 3) while the task works, then `"state":
"error"` with a non-empty `error` and exit code **1** — never a job that stays
`running` until a timeout.

```json
{"job_id": "20261214-smoke-broken-9f8e7d6c", "state": "error", "summary": "", "error": "spec input data/sample.csv not found", "started_at": null, "updated_at": null, "worker": null, "age_seconds": null}
```

## Step 6a — the env credential path and the pending code → 0 sequence

The scheduler path (Airflow and friends) passes the credentials as JSON text in
`GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON` instead of a file path, and polls on the
exit code. Do this by hand once to prove the path and the pending code:

```bash
# exactly one credential form: unset the file path, set the JSON text
unset GEMINI_BRIDGE_GOOGLE_CREDENTIALS
export GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON="$(cat ~/.config/gemini-bridge/credentials.json)"

# pending code -> 0: 3 means queued or running, so keep polling
while :; do
  gemini-work-bridge status <job_id> > /tmp/gwb-smoke/status.json
  code=$?
  [ "$code" -eq 3 ] || break
  sleep 10
done
echo "status exit code: $code"
cat /tmp/gwb-smoke/status.json
```

Expected: the first polls exit **3** with `"state": "queued"` or `"running"`,
then the loop stops with exit code **0** and `"state": "ok"`. Setting both
credential forms, or neither, is a usage error (exit **2**). The credential
value itself never appears on stdout or stderr, including when it is invalid
JSON.

## Step 7 — a missing job is not found

```bash
gemini-work-bridge status no-such-job-000
```

Expected: `"state": "not_found"` and exit code **4**.

```json
{"job_id": "no-such-job-000", "state": "not_found", "summary": "", "error": "job no-such-job-000 not found under gemini-bridge", "started_at": null, "updated_at": null, "worker": null, "age_seconds": null}
```

## Step 8 — clean up

```bash
gemini-work-bridge cleanup <job_id>
```

Expected: `"cleaned": true`, exit code 0. The job's `inbox/` and `outbox/`
folders are gone from Drive.

```json
{"job_id": "20261214-smoke-1a2b3c4d", "cleaned": true}
```

Then remove the local files:

```bash
rm -rf /tmp/gwb-smoke
```

## Done when

Every step shows the expected output and exit code. A failure in step 2 or 3 is
usually the worker side (trigger filter, root folder, or the prompt); a failure
in step 1 or 5 is usually the client side (credentials, scopes, or the wire
contract).
