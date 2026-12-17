---
name: gemini-bridge-job
description: Prepare and submit an offline job to a Gemini scheduled task through gemini-work-bridge. Use when an agent hands analysis, grading, parsing or summarising work to your Gemini app. Covers the self-contained job brief, the data bundle, the pre-submit checks and how to verify the result.
---

# Gemini bridge job

A bridge job is an **offline job with LLM support**. The worker is a Gemini
scheduled task. It has no access to your machine, your repository, your tickets or
this conversation, and it keeps no memory between jobs. It knows only what is
in the bundle: `spec.json` and the files under `data/`.

So the job is a hand-off to a contractor who cannot ask questions. Decide every
open choice yourself before you submit. Never send a question to the worker,
and never stop to ask the user something the brief can settle.

## Workflow

1. **Collect the data first, from the source of truth.** Start from the
   structured store (a database, a warehouse table, an API). Go to raw logs or
   transcripts only for what the structured data cannot answer, and record
   where each file came from.
2. **Write the brief** from [brief-template.md](brief-template.md). Fill every
   section. Delete none. Take the data dictionary from the `pack` summary: do not
   open the raw files.
3. **Build the bundle** by the rules below with `gemini-work-bridge pack --src
   <raw_path> ... --out <data_dir>`: it flattens the files to unique names,
   writes `manifest.csv` and prints the bounded schema summary (columns, enum
   values, sample lines, line counts).
4. **Run the pre-submit checks** below. `gemini-work-bridge check --data-dir <dir>
   --prompt-file brief.md --expected-output ...` runs the mechanical ones;
   `submit` runs the same checks and uploads nothing if one fails.
5. **Submit and wait.** `gemini-work-bridge submit --data-dir <dir> --prompt-file
   brief.md ...`, then `gemini-work-bridge wait <job_id> --out <dir>`
   (use `--rewake-after-minutes 20` when the job may wait behind another, and
   `--cleanup` to remove the job after the fetch).
6. **Verify the result** before you use it. See "After the result".

## The brief: what makes the result right

Most wrong answers come from the brief, not from the model. Each rule below
fixes a failure seen on a real job.

- **Data dictionary for every file.** Give each column its meaning and unit,
  and the meaning of every value of every status or enum column. A worker that
  is not told that a status is a deliberate pause will count it as a failure.
- **State the direction of every metric.** Say whether up is good or bad, and
  why. Do not make the worker guess. A worker that is not told that a behaviour
  is a defect may report its disappearance as a regression.
- **Classify known message or event types.** When the data holds
  system-generated messages (wakes, check-ins, retries, reminders), list each
  type with a pattern that identifies it, and say which ones count toward the
  metric.
- **Name known incidents and confounders.** Outages, migrations or a partial
  time window change what a number means. List them so the worker can separate
  them from the effect being measured.
- **Bundle every input the question needs.** If the question compares prompt
  sizes, include the prompts. If it counts escalations, include the
  escalations. A missing input becomes a silently skipped metric.
- **Say what is out of the data.** If a source is unavailable, say so in the
  brief and tell the worker to report the metric as not computable.
- **Ask for read-proof metrics.** Ask for the row counts and file counts the
  worker actually loaded, plus one cross-check that you can recompute locally.
  When a source spans several files and one of them is enough (a full
  transcript beside its chunks), name the files the worker may skip, so a
  read count below the file count is expected, not a gap.
- **Large inputs: ask for code.** The worker's context holds roughly 1M tokens,
  about 4 MB of text. For larger inputs, tell it to parse the files with code
  execution, streaming line by line, and to list any file it could not open.

## Output rules

- Ask for **plain files** with exact names, such as `report.md` and
  `metrics.json`. Say "write a plain text file, not a Google Doc". The worker
  may otherwise save Markdown as a native Google Doc, which a binary download
  does not fetch.
- Give the structure of each output file: table columns, JSON keys.
- `result.json` is written last by the worker's standing prompt. Ask for your
  read-proof metrics inside its `metrics` object.

## Bundle rules

- **Unique file names.** `pack` makes them for you: it flattens every source
  file to a unique name (a colliding basename takes its source path joined with
  `__`, then `__2`, ...), so never reuse a basename such as `transcript.jsonl`
  across folders without packing.
- **A manifest.** `pack` writes `manifest.csv` with one row per copied file:
  `name`, `source`, `window` or group, and `size_bytes`; `--source-label` and
  `--window` fill those columns. Make sure the row count equals the file count
  (it does after `pack`; do not edit the files afterwards).
- **Text formats.** Prefer CSV, JSONL, JSON, Markdown and plain text. Avoid
  binary formats the worker cannot read.
- **Size.** The bundle limit is 100 MB. Upload time grows with size, at
  roughly 0.35 to 0.5 MB/s through the Drive API in our runs.
- **No secrets.** Strip tokens, keys, e-mail addresses and passwords from
  every file. The bundle lands in Google Drive.

## Pre-submit checks

The CLI enforces unique names, the manifest count, the size limit, a secret scan and
named outputs (`check`, and again inside `submit`). Waive one only with
`--skip-check <name>` and a reason. The rest is judgement and stays with you.

- [ ] Every section of the brief is filled. No placeholder text remains.
- [ ] Every status value in the data appears in the data dictionary.
- [ ] Every metric states its direction.
- [ ] Every file the brief names exists in `data/`, and every file in `data/`
      is described in the brief.
- [ ] Manifest rows equal file count. File names are unique.
- [ ] Output files are named, typed and asked for as plain files.
- [ ] Read-proof metrics are requested in `result.json`.
- [ ] The bundle is under 100 MB and holds no secrets.

## Operating notes

- **One job per worker at a time, and wakes are not queued.** A scheduled task
  runs one job at a time. A wake that arrives while it is busy is dropped: in a
  test, three jobs sent 12 s apart produced one result. The other two stayed
  `queued` until they were woken again. A worker also dropped every wake sent
  within about 15 minutes after a run ended, and fired on wakes sent 20 or more
  minutes after, so plan for about one job per worker per 20 minutes. Send one
  job per worker, wait for its result, then send the next. A job that stays
  `queued` long after its wake needs a re-wake: `gemini-work-bridge wake
  <job_id>`, or poll with `status --rewake-after-minutes 20` to re-wake
  automatically, up to `--max-wakes`.
- **Several workers.** The cooldown belongs to each worker, so several scheduled
  tasks, each with its own wake alias, run jobs in parallel. Run
  `gemini-work-bridge workers --workers <aliases> --pick` and pass the
  `recommended_recipient` as `--recipient`. Exit 3 means no worker is ready: wait
  and check again. The command treats a worker as busy while it has a job
  `queued` or `running`, and as cooling for 20 minutes after its last job. It
  cannot see a run started outside Drive, such as a manual Gemini or Spark run,
  so do not start one by hand on a pool worker. Pass the **same** `--recipient` on
  every `wake` and `status --rewake-after-minutes` for that job: a re-wake goes
  to the recipient of that call, not to the worker the job was first sent to.
  Setting up and adding workers is in `docs/worker-pool.md` in the
  gemini-work-bridge repository.
- **Reading status.** `gemini-work-bridge status <job_id>` reports `queued`
  (exit 3), `running` (exit 3, from the worker's `status.json` claim marker),
  `ok` (exit 0), `error` (exit 1) or `not_found` (exit 4). Only a worker on
  prompt v2 (see `docs/worker-prompt.md`) writes the claim marker; an
  older worker's jobs stay `queued` until they finish. A job that stays
  `queued` long after its wake usually waits behind another job on the same
  worker, or the worker never fired: check the worker chat in the Gemini app.
- **The model is the task's model.** The brief cannot choose the model. Change
  it on the scheduled task in the Gemini app.
- **Each run is independent.** There is no memory between jobs, so a re-run
  needs the full brief and bundle again.

## After the result

1. `gemini-work-bridge wait <job_id> --out <dir>` (or `fetch` once the
   job is finished) pulls the outputs, and the JSON lists each local file path
   and size without printing a file body. If an expected output is missing,
   check the outbox for a Google Doc of the same name and export it as text.
2. Compare the read-proof metrics with your bundle: rows, files.
3. Recompute two or three headline numbers locally from the same data. Accept
   the result only when they match.
4. Read the conclusions against the data dictionary. A conclusion that
   contradicts a stated metric direction is a brief defect: fix the brief
   for the next run.
5. `gemini-work-bridge cleanup <job_id>` once you have the outputs.
