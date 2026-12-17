# AGENTS.md

Guidance for agents working in this repository. `README.md` explains what the
package does; this file explains how to change it.

## Layout

```
src/gemini_work_bridge/
  __init__.py        public API
  py.typed
  contract.py        wire contract: schema 1.0, job ids, wake subject
  config.py          BridgeConfig, SmtpConfig, resolve_remote_root
  errors.py          the error hierarchy (includes JobNotFoundError)
  bundle_check.py    pre-upload bundle checks (names, manifest, size, secrets, outputs)
  pack.py            flatten, manifest and bounded summary for a data folder (CLI pack)
  payload.py         stdlib CSV/JSONL/SQLite writers and the bundle guard
  client.py          GeminiBridgeClient with submit/status/poll/fetch/gc
  transport.py       SshTransport (ssh/rsync subprocesses)
  drive.py           DriveConfig, DriveTransport, build_drive_client
  wake.py            send_wake (SMTP) and GmailWake
  google_api/        slim Google layer (credentials, drive, gmail)
  cli/main.py        the click CLI
  __main__.py        python -m gemini_work_bridge
tests/               unit tests on fake Drive/Gmail services
skills/gemini-bridge-job/  agent skill: job brief, bundle rules, checks
docs/                setup-guide, cli-reference, python-api, worker-prompt,
                     worker-pool, airflow, usage-and-terms, live-smoke-test
docs/diagrams/       architecture, sequence and CLI walkthrough SVGs
examples/eval-grading/  a runnable JSONL grading job
.github/workflows/
  ci.yml             lint, tests and pre-commit on GitHub-hosted runners
  repo-guards.yml    release-please-lint from gh-actions-commons
  release-please.yml release PR on main, then tag the release
  publish-pypi.yml   public PyPI via Trusted Publishing (gated by PYPI_PUBLISH_ENABLED)
release-please-config.json, .release-please-manifest.json  release-please setup
.github/ISSUE_TEMPLATE/  bug report and feature request forms
.github/PULL_REQUEST_TEMPLATE.md  the pull-request checklist
.github/CODEOWNERS   `* @Shadowsong27`
```

Keep runtime dependencies minimal: only `pydantic`, `click`,
`google-api-python-client` and `google-auth`.

## Dev commands

```bash
uv sync --group dev
uv run pytest
uv run ruff check
uv run ruff format --check
uv run pre-commit run --all-files
```

## Wire compatibility rule

`SCHEMA_VERSION` (`1.0`), the wake subject `[gemini-bridge] job:<job_id>`, the
Drive layout (`<root>/inbox/<job_id>/{data/*, spec.json last}` and
`<root>/outbox/<job_id>/{outputs, status.json, result.json last}`) and the wake
body text are frozen. Never change them without a schema bump and a matching
change to the worker side, because existing Gemini scheduled tasks depend on
them.

`inbox/<job_id>/wakes.json` is a caller-owned wake log (`{"job_id", "wakes": [ISO
times], "recipients": [alias | null]}`) that `wake` appends to and
`status --rewake-after-minutes` reads. `recipients` is additive, index-aligned
with `wakes` (`null` when unknown), and read by `workers`. The worker never reads
the log, so it is additive inside schema `1.0`.

`outbox/<job_id>/status.json` is an optional, additive worker file of schema
`1.0`; an old worker never writes it and still completes jobs, and its fields
(`schema_version`, `job_id`, `state`, `started_at`, `worker`, `updated_at`) are
frozen like the others. `result.json` stays the commit marker.

The CLI exit codes are frozen with them, because schedulers call the bridge
through the CLI (`BashOperator` / `BashSensor`, never the Python API):

| Code | Meaning |
|---|---|
| 0 | success (`result.json` status `ok` from `status`/`wait`/`fetch`, `check` or `pack` passed, or `submit`/`cleanup`/`gc` succeeded) |
| 1 | any error: `result.json` status `error`, a failed `check`/`pack`, or a transport/contract failure (one JSON object still prints on stdout) |
| 2 | usage error (click; nothing on stdout) |
| 3 | not finished yet: `queued` or `running` (`status`, and `wait` when it reaches its timeout), or `workers --pick` with no worker ready. The only pending code, used as a `BashSensor` `retry_exit_code` |
| 4 | job not found (`status`/`wait`/`fetch`/`wake`) |

Never renumber these without the same schema-bump process, and never add a second
"pending" code. Every command prints exactly one JSON object on its last stdout
line; log lines and error text go to stderr.

## Testing rule

Unit tests run on in-memory fake Drive and Gmail services. Never make a live
Google call in a test, and never require real credentials in CI. A behaviour
that needs a live call is documented as a manual smoke test, not tested here.

## Commits

Use Conventional Commits (for example `feat:`, `fix:`, `docs:`, `test:`,
`chore:`). Keep one logical change per commit.

## Releases

Versions come from Conventional Commits through release-please: a merged
`feat:` opens a minor, a `fix:` a patch, and a `!` (or `BREAKING CHANGE:`
footer) a major while pre-1.0. release-please opens a release PR that bumps
`pyproject.toml` and writes `CHANGELOG.md`; merging it tags
`gemini-work-bridge-v<version>`.

- Never edit the version in `pyproject.toml`, `.release-please-manifest.json` or
  `CHANGELOG.md` by hand. Do not create `CHANGELOG.md` by hand.
- Public PyPI publishing runs via Trusted Publishing (`publish-pypi.yml`) once
  `PYPI_PUBLISH_ENABLED=true` is set and the PyPI Trusted Publisher is
  configured.

## Secrets

No credential is ever logged or committed. The credential loader accepts only
an `authorized_user` OAuth JSON, and its error messages never echo a credential
value. Do not put a personal email address in the repository.
