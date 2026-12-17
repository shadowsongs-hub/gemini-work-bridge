## Context

Source: FND-61, which became from intake item FND-60. FND-60 holds the full scope and the
acceptance list, quoted in short here:

- record `recipient` in `inbox/<job_id>/wakes.json` (additive);
- `GeminiBridgeClient.workers(recipients=None, cooldown_minutes=20)` and `pick_worker(...)`,
  per-worker frozen dataclass records with `state` in `running | queued | cooling_down |
  idle`, `active_job_id`, `last_job_id`, `last_finished_at`,
  `cooldown_remaining_seconds`, `ready_at`;
- `gemini-work-bridge workers` with `--workers` (repeatable or comma-separated; falls
  back to `GEMINI_BRIDGE_WORKERS`, then `[GEMINI_BRIDGE_WAKE_RECIPIENT]`),
  `--cooldown-minutes` (default 20), `--pick`; default output
  `{"workers": [...], "recommended_recipient": ..., "cooldown_minutes": 20, "checked_at": ...}`;
- docs and skill updates, with the caveat that a manual Spark trigger outside Drive is
  not visible;
- acceptance: unit tests for `running` (status.json, no result.json), `queued` (wakes.json
  with recipient, no status.json), `cooling_down` (result.json < 20 min ago, exact
  remaining seconds), `idle` (>= 20 min ago, or never seen), a `wakes.json` without
  `recipient`, `--pick` ordering, and a non-zero exit when every worker is busy or
  cooling; `uv run pytest` passes.

Facts verified on `origin/main` @ `6088a74`:

- `client.py` `wake()` writes `{"job_id", "wakes": [ISO strings]}`; `wakes()` parses each
  entry with `datetime.fromisoformat` and treats any parse failure as "no wakes".
- The wake recipient is known at wake time: `GmailWake.recipient` (`wake.py`) or
  `SmtpConfig.recipient` (`config.py`). `submit`, `wake` and `status --rewake-after-minutes`
  all go through `client.wake`.
- `outbox/<job_id>/status.json` `worker` is the scheduled task's own free-text name
  (`docs/worker-prompt.md` line 102, `docs/worker-pool.md` "Add a worker" step 4). It is
  not the wake alias. So the only join key from a job to an alias is the wake log.
- `JobResult` has no finish time. `result.json` is written last, so its Drive
  `modifiedTime` is the finish time.
- `DriveApi` lists `id, name, mimeType, createdTime, trashed` only (`google_api/drive.py`
  `_LIST_FIELDS`). `DriveItem` has no modification time. No transport has a folder
  listing method; `DriveTransport.gc` calls `find_children` directly.
- The CLI builds only Drive clients (`cli/main.py` `_build_client` -> `build_drive_client`).
- The fake Drive service already stores `modifiedTime` (`tests/fakes.py` line 252).
- Exit codes are frozen (AGENTS.md): `3` is the only pending code, and no second pending
  code may be added. Every command prints exactly one JSON object on its last stdout line.

## Goals / Non-Goals

**Goals:**
- One library call and one CLI command that report each worker's state from Drive alone.
- `pick_worker` returns the least recently used idle alias, or `None`.
- Old `wakes.json` files and old clients keep working.

**Non-Goals:**
- No scheduler, lock or reservation: two callers that pick at the same moment can pick the
  same worker. The docs say so.
- No SSH transport support for `workers` (the ticket scopes it to Drive).
- No change to the worker prompt, `status.json`, `result.json` or the wake email.
- A Spark or Gemini run started outside Drive is not visible and is not inferred.

## Decisions

**D1 [planner-decided, H3] `recipients` is a parallel list in `wakes.json`.**
`wake()` writes `{"job_id", "wakes": [ISO], "recipients": [alias | null]}`, the two lists
index-aligned, oldest first. The reader pairs them only when both are lists of equal
length; otherwise every recipient of that log reads as unknown. A job's attributed alias is
the recipient of its latest wake that has one. `wakes()` keeps its return type (a list of
datetimes); a private `_wake_log(job_id)` returns `(moment, recipient)` pairs and `wakes()`
uses it.
Rejected: (a) entries become objects `{"at", "recipient"}`. An old client would fail to
parse them, read "no wakes", and re-wake the job at once on every `status
--rewake-after-minutes` call, up to `--max-wakes`. (b) One top-level `recipient`. It loses
the per-wake recipient when a re-wake goes to another alias, and the ticket asks for it per
entry. An old client that appends a wake rewrites the log without `recipients`; the job then
reads as unattributed (R2).

**D2 [planner-decided, H3] Stale active jobs stop counting after `stale_minutes` (default
120).** `workers()` takes `stale_minutes=120`. A `running` job counts only while its last
activity is within that window: the newest of `status.json` `updated_at`, `started_at` and the
file's Drive `modifiedTime` (only `modifiedTime` when the file does not parse). A `queued` job
counts only while its latest wake is within the window. A stale job adds no occupancy and no
finish time. 120 minutes is six cooldowns: a re-wake every 20 minutes keeps a genuinely
waiting job fresh, and a crashed worker frees itself in two hours.
Rejected: (a) no bound. One crashed run would mark its worker `running` forever and `--pick`
would never choose it. (b) The job's own `spec.json` `timeout_minutes`. It needs one more
Drive read per job, and the worker does not enforce it. (c) A new CLI option. The ticket fixes
the CLI options; the API parameter is enough for callers that need another window.

**D3 [planner-decided, H3] Least recently used order.** `pick_worker` chooses among `idle`
workers only. Order: a worker with no known finished job first, then by `last_finished_at`
ascending. Ties keep the order of the `recipients` list (or alias order when the list was not
given). This spreads jobs to never-used workers first and is deterministic for tests.
Rejected: alphabetical among never-seen workers. It ignores the caller's own pool order.

**D4 [planner-decided, H3] The listing helper is `DriveTransport.list_dir(path)`.**
It resolves the folder and returns `DriveApi.find_children(folder_id)` as `DriveItem`s, or `[]`
when the folder does not exist. `DriveItem` gains `modified_time: datetime | None = None`
(last field, so positional construction keeps working); `_LIST_FIELDS` and `_GET_FIELDS` add
`modifiedTime`; a missing value falls back to `created_time`. `workers()` raises
`GeminiBridgeError` naming the Drive transport when `self.transport` has no `list_dir`.
Rejected: (a) the client calls `DriveApi` directly. It breaks the transport seam every other
client method uses. (b) `list_dir` on `SshTransport` too. Out of scope; the CLI is Drive-only.

**D5 [planner-decided, H3] `--pick` prints one JSON object and exits `3` when no worker is
ready.** `--pick` prints `{"recommended_recipient": "<alias>"}` and exits `0`, or
`{"recommended_recipient": null}` and exits `3`. The ticket says "print only the chosen ready
recipient", but AGENTS.md freezes "every command prints exactly one JSON object on its last
stdout line"; the frozen repo rule wins, and the object holds only the recipient. Exit `3` is
the repo's one pending code, so a `BashSensor` with `retry_exit_code=3` can wait for a free
worker. Without `--pick`, `workers` exits `0` whatever the states.
Rejected: (a) a bare alias on stdout. It breaks the one-JSON-object rule that schedulers parse.
(b) exit `1`. A scheduler could not tell "pool busy" from a Drive failure. (c) a new exit code.
AGENTS.md forbids a second pending code.

**D6 [planner-decided, H3] The scan reads only jobs created in the last `lookback_hours`
(default 24).** `workers()` lists `<root>/outbox` (folders only), keeps folders whose name
passes `validate_job_id` and whose `created_time` is within the lookback, and for each:
1. `list_dir(outbox/<job_id>)`; `result.json` present -> finished at its `modified_time`;
   else `status.json` present -> running candidate (read and parse it, D2); else queued
   candidate;
2. `_wake_log(job_id)` for the attributed alias (D1). A queued candidate with no wake is
   skipped (a half-finished submit). A job with no attributed alias is skipped and logged at
   debug level.
Jobs older than the lookback cannot be active (D2 is shorter) and only affect LRU order: a
worker whose last job is older reads as never seen. `gc` defaults to 14 days, so a full scan
could read hundreds of jobs; 24 hours bounds the cost to a few Drive calls per recent job.
Rejected: a full scan of every job until `gc`. Cost grows with history for no state change.

**D7 State per worker.** Precedence: `running` > `queued` > `cooling_down` > `idle`.
`active_job_id` is the most recently active job of the winning active state, else `None`.
`last_job_id` and `last_finished_at` come from the latest finished job. `cooling_down` when
`now - last_finished_at < cooldown`; `idle` when it is `>=` (the ticket's ">= 20m") or no finished
job is known. `cooldown_remaining_seconds` is `ceil(cooldown - elapsed)` as an int when
`cooling_down`, `0` when `idle`, `None` when `running` or `queued`. `ready_at` is
`last_finished_at + cooldown` when a finished job is known and the worker is not active,
else `None`. The record also carries `worker`: the task name from the latest parseable
`status.json`, else `None`. `workers()` takes `now: datetime | None = None` so tests get exact
seconds; the CLI passes none.
Source: the ticket's states and fields; precedence per docs/worker-pool.md "Send jobs across
the pool" step 2.

**D8 Which workers are listed.** With `recipients` given (de-duplicated, order kept), exactly
those aliases are listed, in that order, including ones never seen; observed aliases not in
the list are left out (a retired worker drops out of the list, per docs/worker-pool.md "Retire a
worker"). With `recipients=None`, every observed alias is listed, sorted by alias.
The library does not read the environment: per the existing pattern, only `from_env`
classmethods and the CLI read env vars (`config.py`, `cli/main.py`). The CLI resolves
`--workers` (each value split on commas, blanks dropped), then `GEMINI_BRIDGE_WORKERS`, then
the group `--recipient` / `GEMINI_BRIDGE_WAKE_RECIPIENT`, then `None`.

**D9 API shape.** In `client.py`: `@dataclass(frozen=True) class WorkerOccupancy` with
`recipient, state, worker, active_job_id, last_job_id, last_finished_at,
cooldown_remaining_seconds, ready_at`; a module function `pick_ready(occupancies)` that applies
D3; `GeminiBridgeClient.workers(recipients=None, cooldown_minutes=20, *, stale_minutes=120,
lookback_hours=24, now=None)`; `pick_worker(...)` with the same parameters, returning
`pick_ready(self.workers(...))`. The CLI calls `workers()` once and `pick_ready` on the result,
so one scan serves both the list and `recommended_recipient`. Export `WorkerOccupancy` from
`__init__.py`. `cooldown_minutes < 0` raises `ValueError` (like `gc`); the CLI uses
`click.IntRange(min=0)`.
Source: `JobStatus` is the existing frozen-dataclass pattern in `client.py`.

CLI default output: `{"workers": [<record with ISO times>], "recommended_recipient": alias |
null, "cooldown_minutes": N, "checked_at": ISO}`. Errors go through the existing `_fail` (exit
`1`, one JSON object).

## Reuse

Searched `origin/main` for `cooldown`, `modifiedTime`, `modified_time`, `list_dir`, `pick`,
`GEMINI_BRIDGE_WORKERS`, and listing calls on `find_children`.

- `DriveApi.find_children` — reused as is by `list_dir` (D4).
- `DriveTransport._resolve_folder` — reused as is by `list_dir`.
- `DriveItem` / `_LIST_FIELDS` — extended with `modified_time` (D4).
- `GeminiBridgeClient.wakes()` — refactored onto a private `_wake_log` (D1); public return
  type unchanged.
- `WorkerStatus.parse` (`contract.py`) — reused as is to read `status.json`.
- `JobStatus` frozen-dataclass pattern — copied for `WorkerOccupancy`.
- CLI `_echo`, `_fail`, `_iso`, `_build_client(wake=False)`, `EXIT_PENDING` — reused as is.
- `tests/fakes.py` `FakeDriveService.add_file` — extended with a way to set `modifiedTime`.
All are minor reuse inside one repo, per agent-practices DR3. No UI is touched.

## Risks / Trade-offs

- **R1** Two callers can pick the same idle worker at once -> documented as a limit; the
  dropped wake is recovered by `status --rewake-after-minutes` as today.
- **R2** An old client that re-wakes a job rewrites `wakes.json` without `recipients`, so that
  job becomes unattributed and adds no occupancy -> documented; mixed client versions on one
  pool should upgrade together.
- **R3** Jobs staged before this change have no recipient and are invisible to `workers` ->
  documented; they age out of the 24-hour lookback.
- **R4** Drive `modifiedTime` of `result.json` can lag the real end of the run by the upload
  time (seconds) -> negligible against a 20-minute cooldown.
- **R5** A run triggered outside Drive (manual Gemini run) is not visible -> documented caveat
  in all three docs, as the ticket asks.
- **R6** Changing `_LIST_FIELDS` alters the query string the fake records -> any test that
  asserts on `fields` is updated in the same task.
