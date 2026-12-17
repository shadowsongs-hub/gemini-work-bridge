# Worker pool

A worker pool is several Gemini scheduled tasks on one Google account. Each task is
one worker. Use a pool to separate independent workloads or models — for
example, one task per job type or per model. A pool is not a way to exceed the
limits of your Google plan: the ~20-minute cooldown per task is an operational
constraint of how Gemini runs scheduled tasks (see [usage-and-terms.md](usage-and-terms.md)).
Each user brings their own credentials; do not run workers on your account for
other people.

This page sets up a pool, adds a worker to it, sends jobs across it and retires
a worker. The single-worker setup is in
[worker-prompt.md](worker-prompt.md).

## How a pool works

Every worker in a pool shares these:

- the standing prompt from [worker-prompt.md](worker-prompt.md);
- the Drive root folder, by default `gemini-bridge`;
- the Google account, which owns the Drive root and receives the wake email.

Each worker has its own:

- **wake alias**, for example `you+gemini-bridge-w2@gmail.com`;
- **task name**, for example `gemini-bridge-w2`;
- **model**, which you set when you create the task.

The caller chooses the worker for each job by the wake alias it passes to
`--recipient`. The job data is in the shared Drive root, so `status`, `fetch`,
`cleanup` and `gc` work the same whichever worker ran the job.

### Limits measured in live runs

The limits below are measured, not documented by Google. In a live run
(2026-12-14), a worker dropped every wake sent 2 to 14 minutes after a run ended
(6 of 6) and fired on every wake sent 20 to 40 minutes after (4 of 4). In a live
run (2026-12-15), one task finished a job and a job sent to a second task 40
seconds later ran at once; a job sent to the task that had just finished, 2.5
minutes after its run, was dropped. So each extra task adds one more job per 20
minutes.

| Limit | Value | Source |
|---|---|---|
| Jobs at a time, per worker | 1. A wake that arrives while the worker is busy is dropped. | 2026-12-14 |
| Cooldown after a run, per worker | A wake sent 2 to 14 minutes after a run was dropped (7 of 7). A wake sent 20 minutes or more after was run (6 of 6). | 2026-12-14, 2026-12-15 |
| Is the cooldown per worker or per account? | Per worker. A second worker ran a job 39 seconds after the first finished. | 2026-12-15 |
| Does a wake reach only its own worker? | Yes, both ways. One job sent to each alias was run by that worker only. | 2026-12-15 |

Not measured: the most scheduled tasks one account may have, and how many runs a
day the Gemini app quota allows. Add workers one at a time and watch for
failures.

### Capacity

A worker is free again about 20 minutes after its last run **ends**. One worker
starts at most one job per (run time + 20 minutes). With N workers:

```
jobs per hour  ≈  N × 60 / (run minutes + 20)
```

For example, 3 workers with 5-minute jobs start about 3 × 60 / 25 ≈ 7 jobs an
hour.

## Naming

Use one pattern and keep it:

| Worker | Task name | Wake alias |
|---|---|---|
| 1 | `gemini-bridge-w1` | `you+gemini-bridge@gmail.com` (the alias from the single-worker setup) |
| 2 | `gemini-bridge-w2` | `you+gemini-bridge-w2@gmail.com` |
| N | `gemini-bridge-wN` | `you+gemini-bridge-wN@gmail.com` |

A Gmail `+` alias needs no setup: mail to it arrives in your normal inbox. The
trigger filter matches the whole address, so `+gemini-bridge` does not match
`+gemini-bridge-w2` (checked 2026-12-15).

Keep the list of aliases in one place that every caller reads, such as an
Airflow Variable or a config file. The bridge does not store it.

## Set up a pool

1. Set up worker 1 by the [Quickstart](../README.md#quickstart): credentials,
   environment, the scheduled task and a first job.
2. Add worker 2 and every later worker by "Add a worker" below.
3. Put every alias in the caller's list.

## Add a worker

1. **Pick the next number.** Take the next free N from your list, and name the
   task `gemini-bridge-wN` and the alias `you+gemini-bridge-wN@gmail.com`.

2. **Create the task in chat.** The Gemini app sets a Gmail trigger only through
   chat. Open a new chat with the model the worker should use, and send the
   message from [worker-prompt.md, "Create the task in
   chat"](worker-prompt.md#create-the-task-in-chat), with:
   - `Name:` the task name from step 1;
   - the filter `to:you+gemini-bridge-wN@gmail.com subject:"[gemini-bridge] job:"`;
   - the same Drive root as the other workers.

3. **Check what Gemini saved.** The filter names the new alias exactly, and the
   instructions are the full standing prompt, not a summary.

4. **Send a probe job to the new worker only.** Make a small bundle and send it:

   ```bash
   mkdir -p probe/data
   printf 'id,value\n1,10\n2,32\n' > probe/data/sample.csv
   echo 'Read data/sample.csv. Write check.json as a plain JSON file (not a Google Doc) with {"rows": <data row count>, "value_sum": <sum of value>}. In result.json metrics put the same two numbers.' > probe/prompt.md

   gemini-work-bridge submit \
     --recipient you+gemini-bridge-wN@gmail.com \
     --data-dir probe/data --prompt-file probe/prompt.md \
     --expected-output check.json:json --job-id probe-wN-001 --timeout-minutes 15
   ```

   Then run `gemini-work-bridge status probe-wN-001` every 30 seconds or so.
   Expect:
   - `running` within about a minute, with `worker` set to the new task's name.
     The worker writes its own name, so it may differ from the task name;
     record what it writes;
   - `ok` a minute or two later, with `rows` 2 and `value_sum` 42 in `metrics`.

   If the job stays `queued` for 5 minutes, open the new task's chat in the
   Gemini app. No run means the filter is wrong.

5. **Check that no other worker ran it.** Run `gemini-work-bridge fetch
   probe-wN-001 --out probe/out` and read `probe/out/status.json`. The `worker`
   field must still be the name you recorded in step 4. Another worker that also ran the job
   would have rewritten it. Then run `gemini-work-bridge cleanup probe-wN-001`.

6. **Add the alias to the caller's list.** Only now does the worker take real
   jobs.

## Send jobs across the pool

The bridge has no scheduler. The caller picks the worker for each job, and
`workers` computes the choice from Drive:

```bash
gemini-work-bridge workers --workers w1,w2 --pick
```

It prints `{"recommended_recipient": ALIAS}` for the least recently used idle
worker and exits 0. When no worker is ready it prints `null` and exits 3, so a
`BashSensor` with `retry_exit_code=3` can wait for one. Then:

1. Send the job with that alias in `--recipient`.
2. The rule `workers` applies: a worker is busy while it has a job `queued` or
   `running`, and cools down for 20 minutes after its last job ended. A worker
   that has never run a job goes first. The full output and states are in
   `docs/cli-reference.md`, "Worker occupancy".
3. Keep the alias list in `GEMINI_BRIDGE_WORKERS` (comma-separated), so the
   command needs no flags. Remove a retired worker from that list.
4. Use the **same** `--recipient` for every later wake of that job. A re-wake
   goes to the recipient of that call, not to the one the job was first sent
   to:

   ```bash
   gemini-work-bridge status JOB_ID \
     --rewake-after-minutes 20 \
     --recipient you+gemini-bridge-w2@gmail.com
   ```

If every worker is busy, wait. A wake sent to a busy worker is dropped. It is
recovered by the re-wake above, but the job then starts more than 20 minutes
late.

The check has these limits:

- **No lock.** Two callers that pick at the same moment can pick the same
  worker. Run one dispatcher per pool, or accept the dropped wake and its
  re-wake.
- **Mixed client versions.** An older client that re-wakes a job rewrites its
  wake log without the `recipients` list, so that job no longer counts as busy.
  Upgrade every caller of the pool together.
- **Jobs staged before this version** carry no recipient and are not counted.
  They leave the 24-hour window on their own.
- **A run started outside Drive is not visible.** A Gemini or Spark run started
  by hand, not by a wake from the bridge, leaves no job folder, so `workers`
  reports its worker as free. Do not start one by hand on a pool worker.

In Airflow, two layouts work:

- **One DAG per worker.** Each DAG passes its own alias and sets
  `max_active_runs=1`, so a worker never gets a second job while one runs.
- **One DAG, alias per run.** The trigger passes the alias in the run's
  `conf`, and every task in the run uses it for `--recipient`.

An Airflow pool on the `submit` task does not limit jobs per worker, because
its slot frees as soon as `submit` returns.

## Retire a worker

1. Remove its alias from the caller's list, so it gets no new jobs.
2. Wait until its last job is `ok` or `error`.
3. Delete the task in the Gemini app.

Retire a worker before you change its model or prompt, then add it back by
"Add a worker". This keeps a job from running on a half-changed worker.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| A job stays `queued` | The worker was busy or in its cooldown when the wake came | Re-wake it with the job's `--recipient` 20 minutes after the worker's last run |
| A re-wake does nothing | It went to the default alias, not the job's worker | Repeat the job's `--recipient` on `wake` and `status --rewake-after-minutes` |
| A job's `worker` changes after it finished | Two workers' filters match the same alias | Give each worker its own alias and check each saved filter |
| A new worker never runs | The saved filter differs from the alias you send to | Read the task's saved filter in the Gemini app and recreate the task if it is wrong |
| Outputs are Google Docs, not files | The task saved a shortened prompt | Recreate the task and check the saved instructions in full |
