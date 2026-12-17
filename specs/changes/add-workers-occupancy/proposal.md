## Why

A worker pool caller must not wake a worker that is busy or in its ~20-minute cooldown:
the worker drops that wake (docs/worker-pool.md, "Limits measured in live runs"). Today
the bridge gives no way to see which worker is free, so agents and DAGs write ad-hoc
Drive scripts. FND-60 (the intake request this task came from) asks for one reusable
library call and one CLI command that infer occupancy and cooldown from Drive.

## What Changes

- `GeminiBridgeClient.wake` records the wake recipient in `inbox/<job_id>/wakes.json`
  as an additive `recipients` list, index-aligned with `wakes`. Old logs without it
  still read.
- New `GeminiBridgeClient.workers(recipients=None, cooldown_minutes=20, ...)` returns one
  frozen `WorkerOccupancy` record per worker alias, with `state` one of `running`,
  `queued`, `cooling_down`, `idle`, plus `active_job_id`, `last_job_id`,
  `last_finished_at`, `cooldown_remaining_seconds` and `ready_at`.
- New `GeminiBridgeClient.pick_worker(...)` returns the least recently used `idle`
  alias, or `None`.
- New `DriveTransport.list_dir(path)` and a `modified_time` on `DriveItem`, so the client
  can list job folders and read file modification times.
- New CLI command `gemini-work-bridge workers` with `--workers`, `--cooldown-minutes`
  and `--pick`. It prints one JSON object, like every other command. `--pick` exits `3`
  when no worker is ready.
- Docs: `docs/cli-reference.md`, `docs/worker-pool.md`,
  `skills/gemini-bridge-job/SKILL.md`, and the `wakes.json` paragraph of `AGENTS.md`.
  They state that a Spark run triggered outside Drive is not visible.

No wire-contract change: `wakes.json` is caller-owned and the worker never reads it.

## Impact

- Code: `src/gemini_work_bridge/client.py`, `drive.py`, `google_api/drive.py`,
  `cli/main.py`, `__init__.py`.
- Tests: `tests/test_client.py`, `tests/test_cli.py`, `tests/test_drive_transport.py`,
  `tests/fakes.py`.
- Public API: additive (`workers`, `pick_worker`, `WorkerOccupancy`, `list_dir`).
- Exit code `3` gains one more use (`workers --pick`, no worker ready); no new code.
- Release: a `feat:` commit, so release-please opens a minor release.
