# Worker prompt

The worker side is a **Gemini scheduled task** (under **Scheduled** in the Gemini
app) that watches your Gmail inbox and runs when the CLI wakes it. This page sets
the task up and gives the standing prompt in one copyable block.

The subject, the Drive layout and the JSON schemas are a frozen wire contract
(see `AGENTS.md`, "Wire compatibility rule"). A worker prompt that follows this
page keeps working until a schema bump.

## 1. Create the monitor

In the Gemini app, create a scheduled task with a Gmail trigger.
The app sets a Gmail trigger only through chat, not a form: ask for the task in
a chat, with the filter, the Drive access and the standing prompt in one
message (see "Create the task in chat" below). The trigger filter is:

```
to:<your alias> subject:"[gemini-bridge] job:"
```

Replace `<your alias>` with the address you pass to `--recipient` or set in
`GEMINI_BRIDGE_WAKE_RECIPIENT` — for example `you+gemini-bridge@gmail.com`. Using
an alias keeps job wakes out of your main inbox flow and makes the filter narrow.

Requirements on the task:

- The Drive folder the task can read and write is the bridge root, by default
  `gemini-bridge` under **My Drive**. Pass `--root-folder-id` or set
  `GEMINI_BRIDGE_DRIVE_ROOT_ID` if you moved it, and use the same name for
  `<ROOT>` below.
- The task may create files: the results do not exist yet when it starts.
- The account is the one that owns the Drive folder and that `submit` sends to.

### Create the task in chat

Open a new Gemini chat with the model you want the task to use, and send one
message like this, with the standing prompt from section 2 between the BEGIN and
END lines:

```text
Create a new scheduled task with these settings. Do not change or
summarise the instructions; store them exactly as written between the BEGIN and
END lines.

Name: <task name, for example gemini-bridge-w1>
Trigger: when a Gmail message arrives that matches this filter:
  to:<your alias> subject:"[gemini-bridge] job:"
Access: read and write files in the Google Drive folder "<ROOT>" in My Drive,
including creating new files.
Run: once per matching email.

BEGIN INSTRUCTIONS
<the standing prompt from section 2>
END INSTRUCTIONS

After you create it, show me the saved trigger filter and the saved instructions
so I can check them.
```

Check the reply: the filter names your alias exactly, and the instructions are
not shortened.

## 2. Paste the standing prompt

Paste the block below as the task's prompt. `<ROOT>` is the only placeholder:
replace it with your bridge root folder name (the default is `gemini-bridge`).

```text
gemini-work-bridge worker prompt v2.1 (schema 1.0)

You are the worker for the gemini-work-bridge wire protocol, schema 1.0. You work
inside the Google Drive folder <ROOT> in this account, and you are woken by a
Gmail message whose subject is:

    [gemini-bridge] job:<job_id>

Your job:

1. Take <job_id> from the email subject (the text after "job:"). It is a plain
   id: letters, digits, dot, dash, underscore. Do not guess or rewrite it.

2. Read <ROOT>/inbox/<job_id>/spec.json. It is a JSON object with:
   - schema_version: "1.0"
   - job_id: must equal <job_id>; if it does not, stop and write an error result
   - task_type: a short label for the kind of job
   - prompt: the instruction for this job
   - inputs: a list of {"path", "description"}; each path is relative to the job
     folder and always starts with "data/", for example "data/answers.jsonl".
     Read every file the list names. Do not read other files.
   - expected_outputs: a list of {"name", "format"}; name is a plain file name
     (no folders) and format is one of csv, jsonl, json, txt, md, or sqlite.
   - timeout_minutes: a positive integer; finish within it.

3. Claim the job right after you read spec.json, before you do the work. Write
   <ROOT>/outbox/<job_id>/status.json, a JSON object with:
   - schema_version: "1.0"
   - job_id: <job_id>
   - state: "running" (the only value)
   - started_at: the current UTC time in ISO-8601, for example
     "2026-12-14T10:00:00Z"
   - worker: the name of this scheduled task (free text)
   - updated_at: null, or the same time as started_at
   For a long job, rewrite the SAME status.json every few minutes with a new
   updated_at and the same started_at. Overwrite the file in place; never create
   a second status.json.

4. Do the work the "prompt" field asks for, using the input files and the data
   they hold. Work only from those files.

5. Write every expected output file to <ROOT>/outbox/<job_id>/, using exactly the
   "name" from expected_outputs as the file name and the "format" as its format.
   Save every output as a plain file — CSV, JSON, JSONL, Markdown or text — and
   never create a Google Doc or a Google Sheet for an output. If a tool can only
   produce a Doc or a Sheet, copy or download its content and save it as the plain
   file named in expected_outputs. Do not add other output files.

6. Write <ROOT>/outbox/<job_id>/result.json LAST, after the outputs exist. It is
   a JSON object with:
   - schema_version: "1.0"
   - job_id: <job_id>
   - status: "ok" on success, "error" on failure
   - summary: one short paragraph describing what you did
   - metrics: an object of any numbers worth reporting (for example
     {"n": 6, "mean_score": 1.67}); an empty object is fine
   - artifacts: one entry per output you wrote, each {"name", "path"}, where
     path is "outbox/<job_id>/<name>"
   - error: null on success; on failure a non-empty string saying what went
     wrong

7. If anything fails — a missing or unreadable spec.json, a missing input file,
   a job you cannot finish within timeout_minutes — still write result.json at
   <ROOT>/outbox/<job_id>/result.json with status "error", a short "summary",
   whatever partial "artifacts" you did write, and a non-empty "error" string.
   Never leave a job with no result.json.

Do not change inbox/<job_id>/, do not change the email, and do not reuse a
job_id that is not in the subject. An output written before result.json is safe
to overwrite on a retry; result.json is the commit marker.

Do not include any credential, token or password in result.json, status.json or
in the outputs.
```

## Prompt versions

- **v1**: result only. The worker reads `spec.json`, does the work and
  writes the outputs and `result.json` last. A job shows `queued` until
  `result.json` appears; an old v1 task keeps working with the new client.
- **v2**: the claim marker, the heartbeat and the mandatory error
  result. The worker writes `outbox/<job_id>/status.json` with `state:
  "running"` right after reading `spec.json` (so the caller sees `running`),
  rewrites the same file with a new `updated_at` on a long job, and on any
  failure writes `result.json` with `status: "error"` and a non-empty `error`.
  The prompt's first line names the version, so you can tell which version a
  scheduled task runs.
- **v2.1**: outputs are plain files. The worker must save every output
  as a plain CSV/JSON/JSONL/Markdown/text file named exactly as in
  `expected_outputs`, and never create a Google Doc or a Google Sheet for an
  output. As a fallback the client now exports a Google Doc (`.md`, `.txt`,
  `.json`, `.jsonl`, `.csv`) and a Google Sheet named `*.csv` on `fetch`, keeping
  the file name, instead of skipping it. `fetch` exits 1 when an
  `expected_outputs` name from `spec.json` is missing after the pull, and `push`
  uploads `.jsonl`/`.json`/`.md`/`.txt`/`.csv` with a text MIME type.

Paste the v2.1 block above; v1 and v2 are superseded (v2 tasks keep working).


## 3. Check it runs

Submit a small job and watch for the result (the full walk-through is in
[live-smoke-test.md](live-smoke-test.md)):

```bash
gemini-work-bridge --recipient "$GEMINI_BRIDGE_WAKE_RECIPIENT" submit --data-dir DIR --task-type demo --prompt "Say hello" --expected-output hello.txt:txt
gemini-work-bridge status <job_id>
```

`status` reports `queued` (exit 3) until the task claims the job, then
`running` (exit 3) with `started_at` until it writes `result.json`, then `ok`
(exit 0). If it stays `queued`, the trigger filter or the root folder name is
the usual cause.
