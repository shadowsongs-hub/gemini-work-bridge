# gemini-work-bridge

[![CI](https://github.com/shadowsongs-hub/gemini-work-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/shadowsongs-hub/gemini-work-bridge/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Delegate offline analytical and research jobs from your CLI, coding agent, or
batch orchestrator to your Gemini app — **Google Drive** for data, a
**Gmail-triggered Gemini scheduled task** as the worker.

> **Personal use only** — built for individual workflows on your own Google account (bring your own OAuth credentials; not for commercial, team-shared, or multi-tenant services).
> First-party Google Drive & Gmail APIs only (no browser automation or scraping). Independent project, not affiliated with Google. See [docs/usage-and-terms.md](docs/usage-and-terms.md).

![Architecture: callers stage a job in Google Drive, a Gmail wake fires the Gemini scheduled task, and the caller fetches the result](docs/diagrams/architecture.svg)

## When to use

| Great fit | Not a fit |
|---|---|
| Offline analytical, grading, parsing, or research batches | Realtime or sub-minute interactive answers |
| High-token workloads where minutes of latency are fine | Strict SLAs or high-concurrency production APIs |
| Offloading heavy analysis from coding agents to your Gemini app | Regulated data not cleared for your Gemini plan |
| Personal, individual workflows on your own Google account (BYOC) | Commercial, team-shared, or multi-tenant services |

## See it in action

**1. Stage, wake, wait and fetch from the CLI** (on [`examples/eval-grading/`](examples/eval-grading/)):

![CLI walkthrough: check, submit, status polls (queued, running, ok) and fetch on the eval-grading example](docs/diagrams/cli-walkthrough.svg)

**2. Your Gemini scheduled task runs it and writes plain outputs back to Drive:**

![Completed eval-grading run in the Gemini app showing Drive links to status.json, grades.jsonl and result.json alongside the saved worker prompt](docs/images/example-task-run.png)

## Quickstart

### Install

```bash
uv tool install git+https://github.com/shadowsongs-hub/gemini-work-bridge@gemini-work-bridge-v0.1.1
# or with pipx:
pipx install git+https://github.com/shadowsongs-hub/gemini-work-bridge@gemini-work-bridge-v0.1.1
```

### 4-step setup

1. **Create a Desktop OAuth client & mint `credentials.json`** with `drive` + `gmail.send` scopes — copyable script in [docs/setup-guide.md](docs/setup-guide.md).
2. **Export your env vars** (use a Gmail `+` alias on your own mailbox):
   ```bash
   export GEMINI_BRIDGE_GOOGLE_CREDENTIALS="$HOME/.config/gemini-bridge/credentials.json"
   export GEMINI_BRIDGE_WAKE_RECIPIENT="you+gemini-bridge@gmail.com"
   ```
3. **Create one or more Gemini scheduled tasks in chat** watching `to:<your alias> subject:"[gemini-bridge] job:"` with the copyable standing prompt in [docs/worker-prompt.md](docs/worker-prompt.md). To run jobs in parallel or use different models, repeat in a separate chat with another `+` alias (e.g. `you+gemini-bridge-w2@gmail.com`) and target it via `--recipient` — see [docs/worker-pool.md](docs/worker-pool.md).
4. **Run the example job:**
   ```bash
   gemini-work-bridge submit \
     --data-dir examples/eval-grading/data \
     --prompt-file examples/eval-grading/prompt.md \
     --expected-output grades.jsonl:jsonl

   gemini-work-bridge wait <job_id> --out out/
   ```

## Use with your coding agent (Skill setup)

This repo ships a ready-to-use agent skill in [`skills/gemini-bridge-job/`](skills/gemini-bridge-job/)
that teaches coding agents how to pack data (`pack`), write self-contained job
briefs, run pre-upload secret/manifest checks (`check`), submit, wait, and verify
results without bloating their own context window.

Install the skill with [`npx skills`](https://skills.sh) or copy it directly into your agent's skills directory:

```bash
# Universal (Claude Code, Codex, Cursor, OpenCode, Gemini CLI, etc.)
npx skills add shadowsongs-hub/gemini-work-bridge
```

Or install manually from a checkout:

```bash
git clone https://github.com/shadowsongs-hub/gemini-work-bridge.git /tmp/gemini-work-bridge

# Claude Code
cp -r /tmp/gemini-work-bridge/skills/gemini-bridge-job ~/.claude/skills/

# Gemini CLI / Antigravity
cp -r /tmp/gemini-work-bridge/skills/gemini-bridge-job ~/.gemini/skills/

# Codex / OpenCode / other Agent Skills-compatible tools
cp -r /tmp/gemini-work-bridge/skills/gemini-bridge-job ~/.agents/skills/
```

Once installed (with `GEMINI_BRIDGE_GOOGLE_CREDENTIALS` and `GEMINI_BRIDGE_WAKE_RECIPIENT` set in your shell), just ask your agent:

> *"Use `gemini-bridge-job` to pack `logs/` and delegate an offline failure-mode analysis to Gemini, then fetch and verify the report."*

## How it works

![Job sequence: the caller uploads to Drive, wakes Gmail, the scheduled task reads and writes back, the caller polls and fetches](docs/diagrams/sequence.svg)

`spec.json` (on upload) and `result.json` (on completion) are always written
**last** as commit markers under frozen schema `1.0`.

| Command | What it does |
|---|---|
| `pack` | Flatten raw files to unique names, write `manifest.csv`, check secrets, print a compact schema summary |
| `check` | Dry-run all 5 offline bundle checks (`unique-names`, `manifest`, `size`, `secrets`, `outputs-named`) |
| `submit` | Run checks, upload `data/*` + `spec.json` to Drive, and send the Gmail wake ping |
| `status` | Print job state (`queued`, `running`, `ok`, `error`, `not_found`) with frozen exit codes (`0`/`1`/`3`/`4`) |
| `wait` | Poll until finished (optional `--rewake-after-minutes`, `--out DIR`, `--cleanup`) |
| `wake` | Re-send a wake email for a `queued` or `running` job |
| `fetch` | Download `outbox/<job_id>/*` (auto-exporting any accidental Google Docs/Sheets) and verify outputs |
| `cleanup` / `gc` | Remove a job's (or old jobs') `inbox/` and `outbox/` folders from Drive |

See [docs/cli-reference.md](docs/cli-reference.md) for all flags, exit codes, re-waking, environment variables, and wire compatibility, and [docs/python-api.md](docs/python-api.md) for programmatic usage.

## Caveats & Stability

> [!WARNING]
> **Pre-1.0 (`Alpha`).** The wire contract (`schema 1.0`) is frozen, while the CLI
> and Python API may still evolve.
>
> - A Gemini scheduled task runs **one job at a time** with an observed ~20-minute
>   cooldown between runs; wakes sent while busy are dropped and recovered via
>   `wake` / `wait --rewake-after-minutes` (see [docs/worker-pool.md](docs/worker-pool.md)).
> - Gemini scheduled tasks are a Google consumer/Workspace product feature and
>   may change without notice.

## Documentation & Community

- [Setup guide](docs/setup-guide.md) — GCP OAuth setup, credential minting script, scheduled task setup & first run
- [Worker prompt](docs/worker-prompt.md) — copyable chat setup message and standing worker prompt (v2.1)
- [CLI reference](docs/cli-reference.md) — full command syntax, exit codes, zero-read workflow, re-waking & env vars
- [Python API](docs/python-api.md) — `build_drive_client`, `JobSpec`, and `write_jsonl`
- [Worker pool](docs/worker-pool.md) — running multiple scheduled tasks for independent workloads or models
- [Airflow integration](docs/airflow.md) — `BashOperator` / `BashSensor` DAG pattern
- [Usage and terms](docs/usage-and-terms.md) — Google APIs used, BYOC model, and user responsibilities
- [Live smoke test](docs/live-smoke-test.md) — manual end-to-end verification walk-through
- [Example job](examples/eval-grading/) · [Agent skill](skills/gemini-bridge-job/)
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Code of Conduct](CODE_OF_CONDUCT.md) · [MIT License](LICENSE)
