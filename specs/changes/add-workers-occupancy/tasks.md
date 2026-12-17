<!-- opsx:tdd-header:begin -->
## Test rule for this change

A test case (TC) in this file names a behaviour that must hold. It is not a request for a new test function.

1. Before you write a test, find the tests that already drive the same code. Extend one, or add a parametrize row.
2. Write a new test function only for a behaviour that no existing test fails on.
3. See each new test fail without your change. A test that passes before the change proves nothing.
4. Cover every TC: with a new test, with an extended test, or with a note under the task, `covered by <test name>`.
5. State two numbers in the pull request: new unit test functions and added source lines. Above 5 new tests and above 1 test for each 10 added source lines, state the reason.
6. A task on a Makefile, a prompt, a document, a preset or a migration gets no unit test. Its proof is the command in its Validation line, run and quoted in the pull request.

The `testing` context has the full rules. It wins over any other test instruction in this file.
<!-- opsx:tdd-header:end -->

<!-- opsx:repos-table:begin -->
## Repositories & Branches

| Repo | Path | Branch | Role |
|------|------|--------|------|
| `gemini-work-bridge` | `~/repos/gemini-work-bridge` | `feat/add-workers-occupancy` | Code changes — occupancy API, Drive listing helper, workers CLI, docs and tests |
<!-- opsx:repos-table:end -->

## 1. Drive listing helper

<!-- opsx:phase-summary:1:begin -->
**Goal**: Give the client a way to list job folders and read Drive modification times (design D4).
**Input**: origin/main @ 6088a74; DriveItem has no modified_time and no transport lists folders.
**Output**: DriveItem.modified_time and DriveTransport.list_dir, with tests.
**Validation**: uv run pytest tests/test_drive_transport.py tests/test_google_api.py exits 0.
<!-- opsx:phase-summary:1:end -->


- [x] 1.1 In `src/gemini_work_bridge/google_api/drive.py`, add `modified_time: datetime | None = None`
      as the last `DriveItem` field, add `modifiedTime` to `_LIST_FIELDS` and `_GET_FIELDS`, and
      parse it in `_to_item`, falling back to `created_time` when absent (design D4, R6).
<!-- opsx:tdd:1.1:begin -->
  - **Input**: uv run pytest tests/test_drive_transport.py tests/test_google_api.py -q
  - **Expected Output**: Exit 0; every DriveItem built from a raw dict has modified_time set
  - **Validation**: Zero failures; a raw item without modifiedTime yields modified_time == created_time
  - **Test Cases (behaviours to cover):**
    - TC1: DriveApi(fake).find_children on items with and without modifiedTime → modified_time equals the parsed modifiedTime, or created_time when absent
<!-- opsx:tdd:1.1:end -->
- [x] 1.2 In `src/gemini_work_bridge/drive.py`, add `DriveTransport.list_dir(path)`: resolve the
      folder with `_resolve_folder`, return `[]` when it does not exist, else the guarded
      `find_children(folder_id)` result (design D4).
- [x] 1.3 In `tests/fakes.py`, let `FakeDriveService.add_file` and `add_folder` take an optional
      `modified` datetime (default: the created time) stored as `modifiedTime`. Add unit tests in
      `tests/test_drive_transport.py` for `list_dir` on an existing and a missing folder, and
      that a listed item carries `modified_time`.
<!-- opsx:tdd:1.3:begin -->
  - **Input**: uv run pytest tests/test_drive_transport.py -q
  - **Expected Output**: Exit 0 with the new list_dir tests passing
  - **Validation**: Zero failed tests
  - **Test Cases (behaviours to cover):**
    - TC1: DriveTransport.list_dir('gemini-bridge/outbox') with two job folders → two DriveItems with their names and modified_time
    - TC2: DriveTransport.list_dir on a path whose folder does not exist → []
<!-- opsx:tdd:1.3:end -->

## 2. Recipient in the wake log

<!-- opsx:phase-summary:2:begin -->
**Goal**: Attribute each job to the wake alias it was sent to (design D1).
**Input**: wake() writes {job_id, wakes} only.
**Output**: wakes.json carries an index-aligned recipients list; old logs still read.
**Validation**: uv run pytest tests/test_client.py exits 0, existing rewake tests included.
<!-- opsx:phase-summary:2:end -->


- [x] 2.1 In `src/gemini_work_bridge/client.py`, add a private `_wake_log(job_id)` returning
      `(moment, recipient)` pairs, oldest first, pairing `wakes` with `recipients` only when both
      are equal-length lists (design D1). Re-implement `wakes()` on it with the same return type
      and the same "unreadable reads as no wakes" behaviour.
- [x] 2.2 In `wake()`, resolve the recipient from `self.waker.recipient` (when present) or
      `self.smtp.recipient`, and write `{"job_id", "wakes", "recipients"}` index-aligned, keeping
      earlier entries' recipients (null when unknown) (design D1). Keep the existing
      "record failure is logged, not raised" path working, including the test that monkeypatches
      `client.wakes` around line 523 of `tests/test_client.py` (adapt it if `wake()` now reads
      `_wake_log`).
- [x] 2.3 Unit tests in `tests/test_client.py`: a wake through a Gmail waker records its
      recipient; a second wake to another alias appends it; an old log without `recipients` still
      reads its wakes and a new wake appends with `null` for the old entries.
<!-- opsx:tdd:2.3:begin -->
  - **Input**: uv run pytest tests/test_client.py -q
  - **Expected Output**: Exit 0 with the new wake-log tests passing
  - **Validation**: Zero failed tests; existing rewake tests still pass
  - **Test Cases (behaviours to cover):**
    - TC1: client.wake(job) with a GmailWake(recipient='w1') → wakes.json holds wakes=[t1] and recipients=['w1']
    - TC2: a second client.wake(job) through recipient 'w2' → recipients == ['w1', 'w2'] aligned with two wakes
    - TC3: an existing wakes.json {job_id, wakes:[t0]} with no recipients, then client.wake via 'w1' → client.wakes(job) returns [t0, t1] and the file holds recipients [null, 'w1']
    - TC4: wakes.json whose recipients length differs from wakes → client.wakes(job) still returns every wake (recipients read as unknown)
<!-- opsx:tdd:2.3:end -->

## 3. Occupancy API

<!-- opsx:phase-summary:3:begin -->
**Goal**: Infer each worker's state and pick the least recently used idle worker (design D2, D3, D6-D9).
**Input**: Phases 1 and 2 merged in the branch.
**Output**: WorkerOccupancy, pick_ready, GeminiBridgeClient.workers and pick_worker, with tests.
**Validation**: uv run pytest tests/test_client.py exits 0 with every acceptance state covered.
<!-- opsx:phase-summary:3:end -->


- [x] 3.1 In `client.py`, add the frozen `WorkerOccupancy` dataclass and the module function
      `pick_ready(occupancies)` (design D3, D9). Export `WorkerOccupancy` from `__init__.py`.
- [x] 3.2 Add `GeminiBridgeClient.workers(recipients=None, cooldown_minutes=20, *,
      stale_minutes=120, lookback_hours=24, now=None)` implementing the scan of design D6, the
      stale bound of D2, the state rules of D7 and the worker list of D8. Raise
      `GeminiBridgeError` when the transport has no `list_dir`, and `ValueError` for a negative
      `cooldown_minutes`.
- [x] 3.3 Add `pick_worker(...)` with the same parameters, returning
      `pick_ready(self.workers(...))` (design D9).
- [x] 3.4 Unit tests in `tests/test_client.py` on the fake Drive, with a fixed `now`, as
      parametrize cases where they share setup: `running` (status.json, no result.json);
      `queued` (wakes.json with recipient, no status.json); `cooling_down` (result.json 5 minutes
      before `now`, `cooldown_remaining_seconds == 900`); `idle` at exactly 20 minutes and for a
      listed alias never seen; a `wakes.json` without `recipients` adds no occupancy; a stale
      `running` job (activity older than `stale_minutes`) reads `idle`; `pick_worker` order
      (never-seen first, then oldest `last_finished_at`) and `None` when all are busy or cooling.
<!-- opsx:tdd:3.4:begin -->
  - **Input**: uv run pytest tests/test_client.py -q
  - **Expected Output**: Exit 0 with every occupancy case passing
  - **Validation**: Zero failed tests; each acceptance state of FND-60 has a case
  - **Test Cases (behaviours to cover):**
    - TC1: job with wakes.json recipient 'w1' and outbox status.json, no result.json, workers(['w1'], now=N) → w1 state 'running', active_job_id == job, cooldown_remaining_seconds None
    - TC2: job with wakes.json recipient 'w1', no status.json and no result.json → w1 state 'queued', active_job_id == job
    - TC3: job for 'w1' whose result.json modifiedTime is N - 5 min, cooldown 20 → state 'cooling_down', cooldown_remaining_seconds == 900, ready_at == finish + 20 min, last_job_id == job
    - TC4: idle cases: result.json at exactly N - 20 min; a listed alias 'w9' with no jobs → state 'idle', cooldown_remaining_seconds 0 (ready_at None for w9)
    - TC5: wakes.json without recipients on a running job, workers(['w1']) → w1 'idle' (the job adds no occupancy)
    - TC6: running job whose status.json updated_at and modifiedTime are N - 3 h, stale_minutes 120 → state 'idle'
    - TC7: pick_worker over w1 (finished N - 2 h), w2 (finished N - 1 h), w3 (never seen) → 'w3'; with w3 removed → 'w1'
    - TC8: pick_worker when every listed worker is running, queued or cooling_down → None
    - TC9: workers on a client whose transport has no list_dir → GeminiBridgeError; workers(cooldown_minutes=-1) → ValueError
<!-- opsx:tdd:3.4:end -->

## 4. CLI command

<!-- opsx:phase-summary:4:begin -->
**Goal**: Expose occupancy to schedulers and agents through `gemini-work-bridge workers` (design D5, D8, D9).
**Input**: Phase 3 API.
**Output**: The workers command with --workers, --cooldown-minutes and --pick, with tests.
**Validation**: uv run pytest tests/test_cli.py exits 0.
<!-- opsx:phase-summary:4:end -->


- [x] 4.1 In `src/gemini_work_bridge/cli/main.py`, add the `workers` command with `--workers`
      (multiple, comma-split), `--cooldown-minutes` (`click.IntRange(min=0)`, default 20) and
      `--pick`. Resolve the list per design D8, build the client with `wake=False`, call
      `workers()` once and `pick_ready` on it, and print the output of design D9; under `--pick`
      print `{"recommended_recipient": ...}` and exit `EXIT_PENDING` when it is null (design D5).
      Errors go through `_fail`.
- [x] 4.2 Unit tests in `tests/test_cli.py`: default output fields and exit 0; `--workers a,b
      --workers c` resolution; fallback to `GEMINI_BRIDGE_WORKERS` then
      `GEMINI_BRIDGE_WAKE_RECIPIENT`; `--pick` prints the least recently used idle alias with
      exit 0; `--pick` with every worker busy or cooling prints a null recipient and exits 3.
<!-- opsx:tdd:4.2:begin -->
  - **Input**: uv run pytest tests/test_cli.py -q
  - **Expected Output**: Exit 0 with the new workers command tests passing
  - **Validation**: Zero failed tests; each invocation prints exactly one JSON object on its last stdout line
  - **Test Cases (behaviours to cover):**
    - TC1: `workers --workers w1,w2` on a fake Drive → exit 0, JSON with keys workers, recommended_recipient, cooldown_minutes == 20, checked_at
    - TC2: list resolution: `--workers a,b --workers c` → [a, b, c]; no flag with GEMINI_BRIDGE_WORKERS='x, y' → [x, y]; neither with GEMINI_BRIDGE_WAKE_RECIPIENT=z → [z]
    - TC3: `workers --workers w1,w2 --pick` with w1 cooling and w2 idle → exit 0, last line {"recommended_recipient": "w2"}
    - TC4: `workers --pick` with every worker busy or cooling → exit 3, last line {"recommended_recipient": null}
    - TC5: `workers --cooldown-minutes -1` → exit 2 (usage error), nothing on stdout
<!-- opsx:tdd:4.2:end -->

## 5. Docs and skill

<!-- opsx:phase-summary:5:begin -->
**Goal**: Document the command, its limits and the wakes.json addition.
**Input**: Phases 1-4.
**Output**: Updated docs/cli-reference.md, docs/worker-pool.md, skills/gemini-bridge-job/SKILL.md and AGENTS.md.
**Validation**: Each file names `gemini-work-bridge workers` and the outside-Drive caveat; pre-commit passes.
<!-- opsx:phase-summary:5:end -->


- [x] 5.1 `docs/cli-reference.md`: add `workers` to the synopsis, a "Worker occupancy
      (`workers`)" section with options, output, states and the outside-Drive caveat, the
      `workers --pick` use of exit `3`, and `GEMINI_BRIDGE_WORKERS` in the environment table.
- [x] 5.2 `docs/worker-pool.md`: in "Send jobs across the pool", replace the manual skip rule
      with `gemini-work-bridge workers --pick`, keep the rule as what the command computes, and
      state its limits (R1, R2, R3, R5). Mention `GEMINI_BRIDGE_WORKERS` as the place to keep the
      alias list.
- [x] 5.3 `skills/gemini-bridge-job/SKILL.md`: in "Operating notes", the "Several workers"
      bullet tells the agent to run `gemini-work-bridge workers --pick` and pass the result as
      `--recipient`, with the outside-Drive caveat.
- [x] 5.4 `AGENTS.md`: update the `wakes.json` paragraph to name the additive `recipients`
      list, and add `workers --pick` (no worker ready) to the exit-code `3` row.

## 6. Verify

<!-- opsx:phase-summary:6:begin -->
**Goal**: Prove the whole repo is green.
**Input**: All earlier phases done.
**Output**: A clean test, lint and format run.
**Validation**: All four dev commands exit 0.
<!-- opsx:phase-summary:6:end -->


- [x] 6.1 Run `uv run pytest`, `uv run ruff check`, `uv run ruff format --check` and
      `uv run pre-commit run --all-files`; all pass.
<!-- opsx:tdd:6.1:begin -->
  - **Input**: uv run pytest && uv run ruff check && uv run ruff format --check && uv run pre-commit run --all-files
  - **Expected Output**: Every command exits 0
  - **Validation**: Zero failed tests, zero lint findings, no files reformatted
<!-- opsx:tdd:6.1:end -->

<!-- opsx:metadata:begin -->
---

## Enhancement Metadata

**Enhanced**: 2026-12-17
**Methodology**: Spec-Driven Development + TDD
**Enhancements Applied**:
- TDD Workflow Header
- Repositories & Branches table
- Phase summaries (Goal/Input/Output/Validation)
- Task-level TDD criteria on 6 task(s)
- 21 test case(s) across complex tasks
- 0 task(s) flagged [MANUAL] (blocking pause)
- 0 task(s) flagged [MANUAL-DEFER] (non-blocking)
- 0 task(s) flagged [OPS]
- 0 task(s) routed to Cross-Repo Follow-ups

**Status**: Ready for implementation.
<!-- opsx:metadata:end -->
