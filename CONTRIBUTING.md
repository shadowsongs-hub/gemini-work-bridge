# Contributing

Thanks for looking at `gemini-work-bridge`. This file covers the workflow a
change goes through, and the rules a change must keep.

## Setup

You need [uv](https://docs.astral.sh/uv/) and Python 3.12.

```bash
git clone https://github.com/shadowsongs-hub/gemini-work-bridge.git
cd gemini-work-bridge
uv sync --group dev
uv run pre-commit install
```

## Commands

```bash
uv sync --group dev
uv run pytest
uv run ruff check
uv run ruff format --check
uv run pre-commit run --all-files
```

Run the first four before every push; CI runs the same. `pre-commit` adds the
YAML, JSON and end-of-file checks the workflows and docs need.

## Commits

Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`,
`fix:`, `docs:`, `ci:`, `test:`, `chore:` ...). They are not cosmetic here:
release-please reads them to choose the next version and to write
`CHANGELOG.md`. A `feat:` opens a minor release, a `fix:` a patch release, and a
`feat!:` (or a `BREAKING CHANGE:` footer) a major one while the package is
pre-1.0 with the current bump settings.

Keep one logical change per commit, and a readable subject in the imperative
mood.

## Rules a change must keep

### Wire compatibility

`schema_version` (`1.0`), the wake subject `[gemini-bridge] job:<job_id>`, the
Drive layout (`<root>/inbox/<job_id>/{data/*, spec.json last}` and
`<root>/outbox/<job_id>/{outputs, result.json last}`) and the wake body text are
frozen. Existing Gemini Spark monitors depend on them. Changing any of them
needs a schema bump and a matching change on the worker side, in the same
change, with the worker prompt in `docs/spark-monitor-prompt.md` updated.

### No live Google calls in tests

Unit tests run on in-memory fake Drive and Gmail services. Never make a live
Google call in a test and never require real credentials in CI. A behaviour that
needs a live call is a manual smoke test in `docs/live-smoke-test.md`, not a unit
test.

### No secrets

No credential is ever logged or committed. The credential loader accepts only an
`authorized_user` OAuth JSON, and its error messages never echo a credential
value. Do not put a personal email address in the repository.

## Pull requests

1. Branch from `main`.
2. Make the change, with tests where a test can cover it.
3. Open a pull request and fill in the template.
4. Wait for `CI` and `repo-guards` to pass; `CODEOWNERS` approval is required to
   merge.
5. Merge with a Conventional Commit subject (the squash subject is what
   release-please reads).

## Releases

Releases come only from release-please:

- Do **not** edit the version in `pyproject.toml`, `.release-please-manifest.json`
  or `CHANGELOG.md` by hand. release-please opens a release PR that bumps them.
- Merging a release PR tags `gemini-work-bridge-v<version>` and publishes the
  wheel and sdist.
- Public PyPI is off until the repository variable `PYPI_PUBLISH_ENABLED` is set.

If a release is wrong, fix the cause and let the next release correct it; a
hand-pushed tag is not the way.
