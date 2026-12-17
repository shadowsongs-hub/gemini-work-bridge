"""``gemini-work-bridge`` CLI: thin click handlers over the client.

Every command prints exactly one JSON object on the last stdout line (logs and
error text go to stderr), so a scheduler can read ``job_id``, ``state`` and
paths from XCom. The exit codes are frozen with the wire contract because
Airflow calls the bridge through the CLI:

===========  ==========================================================
``0``        success: ``status``/``wait``/``fetch`` of an ``ok`` result, a
             ``check``/``pack`` that passes, or
             ``submit``/``wake``/``cleanup``/``gc`` succeeding
``1``        error: a ``result.json`` status ``error``, a failed bundle
             ``check``/``pack``, a ``wake`` of a finished job, or any
             transport/contract failure (one JSON object still prints)
``2``        usage error (click; nothing on stdout)
``3``        not finished yet: ``queued`` or ``running`` (the only pending
             code; a ``BashSensor`` uses it as ``retry_exit_code``, and
             ``wait`` exits 3 when it reaches its timeout)
``4``        job not found
===========  ==========================================================

``fetch`` also exits 1 when a job's ``result.json`` is ``ok`` but an
``expected_outputs`` name from its ``spec.json`` is missing after the pull; the
JSON object then carries a ``missing_outputs`` list.

``check`` dry-runs the bundle checks (``unique-names``, ``manifest``, ``size``,
``secrets``, ``outputs-named``) and needs no credentials. A failed ``check`` or
``submit`` prints one JSON object holding ``checks``, ``failures`` and
``waived`` and exits 1; a ``submit`` that passes adds the ``waived`` list to its
success output.

``pack`` flattens source files into a new or empty ``--out`` folder, writes
``manifest.csv`` and runs the same offline checks (except ``outputs-named``)
without credentials; it exits 0 on pass, 1 on a check failure and 2 on a usage
error. ``wait`` polls until ``ok``/``error``/``not_found`` or the timeout
(exit 3 while still ``queued`` or ``running``) and can fetch an ``ok`` job's
outputs with ``--out DIR [--cleanup]`` (``--fetch`` is accepted as an optional
flag).
"""

import dataclasses
import json
import os
import re
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import click

from gemini_work_bridge.bundle_check import CHECK_NAMES, check_bundle
from gemini_work_bridge.client import pick_ready
from gemini_work_bridge.contract import JobSpec, validate_job_id
from gemini_work_bridge.drive import DriveConfig, build_drive_client
from gemini_work_bridge.errors import (
    BundleCheckError,
    GeminiBridgeError,
    MissingOutputError,
)
from gemini_work_bridge.pack import (
    PACK_CHECK_NAMES,
    PackError,
    PackUsageError,
    pack_bundle,
)
from gemini_work_bridge.payload import inputs_from_dir

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_PENDING = 3
EXIT_NOT_FOUND = 4
WAIT_MAX_OUTPUTS = 100


def _resolve_recipient(ctx, recipient=None):
    return recipient or (ctx.obj or {}).get("recipient") or None


def _build_client(ctx, wake=True, recipient=None):
    opts = ctx.obj or {}
    credentials_path = opts.get("credentials_path")
    credentials_json = opts.get("credentials_json")
    resolved_recipient = _resolve_recipient(ctx, recipient)
    if bool(credentials_path) == bool(credentials_json):
        raise click.UsageError(
            "exactly one of --credentials (GEMINI_BRIDGE_GOOGLE_CREDENTIALS, a "
            "file path) and --credentials-json "
            "(GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON, the authorized_user JSON "
            "text) is required"
        )
    if credentials_json:
        try:
            credentials_info = json.loads(credentials_json)
        except ValueError:
            # Never chain or echo the value: a JSON error message is not a
            # place to leak a credential.
            raise click.UsageError(
                "--credentials-json is not valid JSON: expected the "
                "authorized_user JSON object as text"
            ) from None
        if not isinstance(credentials_info, dict):
            raise click.UsageError(
                "--credentials-json must be a JSON object holding the "
                "authorized_user credentials"
            )
        config = DriveConfig(
            credentials_info=credentials_info,
            root_folder_id=opts.get("root_folder_id") or None,
            root_folder_name=opts.get("root_folder_name") or "gemini-bridge",
            recipient=resolved_recipient,
        )
    else:
        config = DriveConfig(
            credentials_path=credentials_path,
            root_folder_id=opts.get("root_folder_id") or None,
            root_folder_name=opts.get("root_folder_name") or "gemini-bridge",
            recipient=resolved_recipient,
        )
    return build_drive_client(config, wake=wake)


def _echo(payload):
    click.echo(json.dumps(payload))


def _fail(exc, job_id=None, extras=None):
    """Print one JSON error object on stdout, the text on stderr, exit 1."""
    message = str(exc)
    payload = {"state": "error", "error": message}
    if job_id is not None:
        payload["job_id"] = job_id
    if extras:
        payload.update(extras)
    _echo(payload)
    click.echo(message, err=True)
    raise SystemExit(EXIT_ERROR)


def _prompt_text(prompt, prompt_file):
    """Return the prompt text; exactly one of --prompt/--prompt-file is required."""
    if bool(prompt) == bool(prompt_file):
        raise click.UsageError("exactly one of --prompt and --prompt-file is required")
    return prompt if prompt else Path(prompt_file).read_text()


def _parse_expected_outputs(items):
    """Parse repeated NAME:FORMAT values into the JobSpec mapping shape."""
    parsed = []
    for item in items:
        if ":" not in item:
            raise click.UsageError(
                f"--expected-output must be NAME:FORMAT, got {item!r}"
            )
        name, fmt = item.split(":", 1)
        parsed.append({"name": name, "format": fmt})
    return parsed


def _default_job_id(task_type):
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "-", task_type)
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    return validate_job_id(f"{stamp}-{cleaned}-{uuid.uuid4().hex[:8]}")


def _iso(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _status_payload(
    job_id,
    state,
    summary="",
    error=None,
    started_at=None,
    updated_at=None,
    worker=None,
    age_seconds=None,
):
    return {
        "job_id": job_id,
        "state": state,
        "summary": summary,
        "error": error,
        "started_at": _iso(started_at),
        "updated_at": _iso(updated_at),
        "worker": worker,
        "age_seconds": None if age_seconds is None else int(round(age_seconds)),
    }


@click.group()
@click.option(
    "--credentials",
    "credentials_path",
    envvar="GEMINI_BRIDGE_GOOGLE_CREDENTIALS",
    default=None,
    help="Path to the authorized_user Google credentials JSON file.",
)
@click.option(
    "--credentials-json",
    "credentials_json",
    envvar="GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON",
    default=None,
    help=(
        "The authorized_user Google credentials JSON text itself (never "
        "printed). Use this instead of --credentials for scheduler secrets."
    ),
)
@click.option(
    "--root-folder-id",
    envvar="GEMINI_BRIDGE_DRIVE_ROOT_ID",
    default=None,
    help="Drive folder id of the bridge root (default: resolve by name).",
)
@click.option(
    "--root-folder-name",
    envvar="GEMINI_BRIDGE_DRIVE_ROOT_NAME",
    default="gemini-bridge",
    help="Bridge root folder name under My Drive.",
)
@click.option(
    "--recipient",
    envvar="GEMINI_BRIDGE_WAKE_RECIPIENT",
    default=None,
    help="Email recipient for the Gmail wake ping (no default; required to wake).",
)
@click.pass_context
def cli(
    ctx,
    credentials_path,
    credentials_json,
    root_folder_id,
    root_folder_name,
    recipient,
):
    ctx.obj = {
        "credentials_path": credentials_path,
        "credentials_json": credentials_json,
        "root_folder_id": root_folder_id,
        "root_folder_name": root_folder_name,
        "recipient": recipient,
    }


@cli.command()
@click.option("--data-dir", required=True, help="Directory holding the input files.")
@click.option(
    "--task-type",
    default="job",
    show_default=True,
    help="Optional short label for the job (used in the default job id and spec.json).",
)
@click.option("--prompt", default=None, help="Inline job instruction text.")
@click.option(
    "--prompt-file", default=None, help="Path to a file holding the job prompt."
)
@click.option(
    "--expected-output",
    "expected_outputs",
    multiple=True,
    help="NAME:FORMAT (repeatable).",
)
@click.option(
    "--job-id", default=None, help="Explicit job id (default: auto-generated)."
)
@click.option(
    "--timeout-minutes",
    default=15,
    show_default=True,
    type=int,
    help="Time budget recorded in spec.json for the worker.",
)
@click.option(
    "--recipient",
    default=None,
    help=(
        "Email recipient for the Gmail wake ping "
        "(overrides GEMINI_BRIDGE_WAKE_RECIPIENT)."
    ),
)
@click.option(
    "--no-wake",
    is_flag=True,
    help="Stage the job in Drive without sending a wake email.",
)
@click.option(
    "--skip-check",
    "skip_checks",
    multiple=True,
    type=click.Choice(CHECK_NAMES),
    help="Waive one named bundle check (repeatable).",
)
@click.pass_context
def submit(
    ctx,
    data_dir,
    task_type,
    prompt,
    prompt_file,
    expected_outputs,
    job_id,
    timeout_minutes,
    recipient,
    no_wake,
    skip_checks,
):
    """Upload a job bundle to Drive and wake the worker."""
    prompt_text = _prompt_text(prompt, prompt_file)
    resolved_recipient = _resolve_recipient(ctx, recipient)
    if not no_wake and not resolved_recipient:
        raise click.UsageError(
            "submit wakes the worker by Gmail: pass --recipient or set "
            "GEMINI_BRIDGE_WAKE_RECIPIENT, e.g. an alias like "
            "you+gemini-bridge@gmail.com (or pass --no-wake to skip the wake)"
        )
    parsed_outputs = _parse_expected_outputs(expected_outputs)
    resolved_job_id = job_id or _default_job_id(task_type)
    report = check_bundle(
        data_dir,
        prompt_text,
        expected_outputs=[output["name"] for output in parsed_outputs],
        skip=skip_checks,
    )
    if not report.ok:
        _fail(
            BundleCheckError(report),
            job_id=resolved_job_id,
            extras=report.to_dict(),
        )
    try:
        spec = JobSpec(
            job_id=resolved_job_id,
            task_type=task_type,
            prompt=prompt_text,
            inputs=inputs_from_dir(data_dir),
            expected_outputs=parsed_outputs,
            timeout_minutes=int(timeout_minutes),
        )
        client = _build_client(ctx, wake=not no_wake, recipient=resolved_recipient)
        state = client.submit(spec, data_dir)
        woken = False
        if not no_wake:
            client.wake(resolved_job_id)
            woken = True
    except GeminiBridgeError as exc:
        _fail(exc, job_id=resolved_job_id)
    _echo(
        {
            "job_id": resolved_job_id,
            "state": state,
            "woken": woken,
            "waived": report.waived,
        }
    )


@cli.command()
@click.option("--data-dir", required=True, help="Directory holding the input files.")
@click.option("--prompt", default=None, help="Inline job instruction text.")
@click.option(
    "--prompt-file", default=None, help="Path to a file holding the job prompt."
)
@click.option(
    "--expected-output",
    "expected_outputs",
    multiple=True,
    help="NAME:FORMAT (repeatable).",
)
@click.option(
    "--skip-check",
    "skip_checks",
    multiple=True,
    type=click.Choice(CHECK_NAMES),
    help="Waive one named bundle check (repeatable).",
)
def check(data_dir, prompt, prompt_file, expected_outputs, skip_checks):
    """Dry-run the bundle checks: no credentials, no Drive call."""
    prompt_text = _prompt_text(prompt, prompt_file)
    parsed_outputs = _parse_expected_outputs(expected_outputs)
    report = check_bundle(
        data_dir,
        prompt_text,
        expected_outputs=[output["name"] for output in parsed_outputs],
        skip=skip_checks,
    )
    if not report.ok:
        _fail(BundleCheckError(report), extras=report.to_dict())
    _echo({"state": "ok", **report.to_dict()})


def _require_recipient(ctx, what, recipient=None):
    if not _resolve_recipient(ctx, recipient):
        raise click.UsageError(
            f"{what} wakes the worker by Gmail: pass --recipient or set "
            "GEMINI_BRIDGE_WAKE_RECIPIENT"
        )


@cli.command()
@click.argument("job_id")
@click.option(
    "--rewake-after-minutes",
    type=click.FloatRange(min=0, min_open=True),
    default=None,
    help=(
        "Re-send the wake when the job is still queued this many minutes after "
        "its last wake (a busy worker drops wakes). Off by default."
    ),
)
@click.option(
    "--max-wakes",
    type=click.IntRange(min=1),
    default=3,
    show_default=True,
    help="Stop re-waking once the job's wake log holds this many wakes.",
)
@click.option(
    "--recipient",
    default=None,
    help="Email recipient for re-wakes (overrides GEMINI_BRIDGE_WAKE_RECIPIENT).",
)
@click.pass_context
def status(ctx, job_id, rewake_after_minutes, max_wakes, recipient):
    """Check the current state of a job."""
    rewake = rewake_after_minutes is not None
    resolved_recipient = _resolve_recipient(ctx, recipient)
    if rewake:
        _require_recipient(ctx, "status --rewake-after-minutes", resolved_recipient)
    rewake_fields = {}
    try:
        client = _build_client(ctx, wake=rewake, recipient=resolved_recipient)
        if rewake:
            job_status, rewoken, wake_count = client.rewake_if_stale(
                job_id, rewake_after_minutes, max_wakes
            )
            rewake_fields = {"rewoken": rewoken, "wakes": wake_count}
        else:
            job_status = client.status(job_id)
    except GeminiBridgeError as exc:
        _fail(exc, job_id=job_id)
    if job_status.state == "not_found":
        _echo(
            rewake_fields
            | _status_payload(
                job_id,
                "not_found",
                error=f"job {job_id} not found under {client.config.remote_root}",
            )
        )
        ctx.exit(EXIT_NOT_FOUND)
    if job_status.state in ("queued", "running"):
        _echo(
            rewake_fields
            | _status_payload(
                job_id,
                job_status.state,
                started_at=job_status.started_at,
                updated_at=job_status.updated_at,
                worker=job_status.worker,
                age_seconds=job_status.age_seconds,
            )
        )
        ctx.exit(EXIT_PENDING)
    result = job_status.result
    _echo(
        rewake_fields
        | _status_payload(
            job_id, result.status, summary=result.summary, error=result.error
        )
    )
    if result.status == "error":
        ctx.exit(EXIT_ERROR)


@cli.command()
@click.argument("job_id")
@click.option(
    "--recipient",
    default=None,
    help=(
        "Email recipient for the Gmail wake ping "
        "(overrides GEMINI_BRIDGE_WAKE_RECIPIENT)."
    ),
)
@click.pass_context
def wake(ctx, job_id, recipient):
    """Re-send the wake ping for a staged job that has no result yet."""
    resolved_recipient = _resolve_recipient(ctx, recipient)
    _require_recipient(ctx, "wake", resolved_recipient)
    try:
        client = _build_client(ctx, wake=True, recipient=resolved_recipient)
        job_status = client.status(job_id)
        if job_status.state == "not_found":
            _echo(
                {
                    "job_id": job_id,
                    "state": "not_found",
                    "woken": False,
                    "wakes": None,
                    "error": (
                        f"job {job_id} not found under {client.config.remote_root}"
                    ),
                }
            )
            ctx.exit(EXIT_NOT_FOUND)
        if job_status.finished:
            _fail(
                GeminiBridgeError(
                    f"job {job_id} already has a result ({job_status.state}); "
                    "nothing to wake"
                ),
                job_id=job_id,
                extras={"woken": False, "wakes": None},
            )
        wake_count = client.wake(job_id)
    except GeminiBridgeError as exc:
        _fail(exc, job_id=job_id)
    _echo(
        {
            "job_id": job_id,
            "state": job_status.state,
            "woken": True,
            "wakes": wake_count,
            "error": None,
        }
    )


@cli.command()
@click.argument("job_id")
@click.option("--out", required=True, help="Local directory to download into.")
@click.option(
    "--cleanup", is_flag=True, help="Remove the job from Drive after downloading."
)
@click.pass_context
def fetch(ctx, job_id, out, cleanup):
    """Download a finished job's outputs from Drive."""
    try:
        client = _build_client(ctx, wake=False)
        job_status = client.status(job_id)
        if job_status.state == "not_found":
            _echo(
                _status_payload(
                    job_id,
                    "not_found",
                    error=f"job {job_id} not found under {client.config.remote_root}",
                )
            )
            ctx.exit(EXIT_NOT_FOUND)
        if not job_status.finished:
            _echo(
                _status_payload(
                    job_id,
                    job_status.state,
                    started_at=job_status.started_at,
                    updated_at=job_status.updated_at,
                    worker=job_status.worker,
                    age_seconds=job_status.age_seconds,
                )
            )
            ctx.exit(EXIT_PENDING)
        result = client.fetch(job_id, out)
        if cleanup:
            client.cleanup(job_id)
    except MissingOutputError as exc:
        _fail(exc, job_id=job_id, extras={"missing_outputs": exc.missing})
    except GeminiBridgeError as exc:
        _fail(exc, job_id=job_id)
    _echo(result.model_dump(mode="json") | {"local_dir": out})
    if result.status == "error":
        ctx.exit(EXIT_ERROR)


@cli.command()
@click.argument("job_id")
@click.pass_context
def cleanup(ctx, job_id):
    """Remove a job's inbox and outbox folders from Drive."""
    try:
        client = _build_client(ctx, wake=False)
        client.cleanup(job_id)
    except GeminiBridgeError as exc:
        _fail(exc, job_id=job_id)
    _echo({"job_id": job_id, "cleaned": True})


@cli.command()
@click.option(
    "--older-than-days",
    default=14,
    show_default=True,
    type=int,
    help="Delete jobs older than this many days.",
)
@click.pass_context
def gc(ctx, older_than_days):
    """Delete old inbox and outbox job folders from Drive."""
    try:
        client = _build_client(ctx, wake=False)
        client.gc(int(older_than_days))
    except GeminiBridgeError as exc:
        _fail(exc)
    _echo({"older_than_days": int(older_than_days), "gc": True})


def _split_worker_names(values):
    """Split comma-separated aliases, dropping blanks and surrounding spaces."""
    return [
        name.strip() for value in values for name in value.split(",") if name.strip()
    ]


def _resolve_workers(ctx, values):
    """Aliases to check: ``--workers``, then GEMINI_BRIDGE_WORKERS, then the wake
    recipient. ``None`` (every alias seen in Drive) when none is set (design D8)."""
    names = _split_worker_names(values) or _split_worker_names(
        [os.environ.get("GEMINI_BRIDGE_WORKERS", "")]
    )
    if names:
        return names
    recipient = _resolve_recipient(ctx)
    return [recipient] if recipient else None


def _occupancy_payload(occupancy):
    payload = dataclasses.asdict(occupancy)
    payload["last_finished_at"] = _iso(occupancy.last_finished_at)
    payload["ready_at"] = _iso(occupancy.ready_at)
    return payload


@cli.command()
@click.option(
    "--workers",
    "worker_values",
    multiple=True,
    help="Worker alias(es) to check: repeat or comma-separate. Falls back to "
    "GEMINI_BRIDGE_WORKERS, then the wake recipient.",
)
@click.option(
    "--cooldown-minutes",
    type=click.IntRange(min=0),
    default=20,
    show_default=True,
    help="Minutes a worker cools down after its last finished job.",
)
@click.option(
    "--pick",
    is_flag=True,
    help="Print only the least recently used idle worker; exit 3 when none is ready.",
)
@click.pass_context
def workers(ctx, worker_values, cooldown_minutes, pick):
    """Report each worker as running, queued, cooling_down or idle, from Drive."""
    aliases = _resolve_workers(ctx, worker_values)
    try:
        client = _build_client(ctx, wake=False)
        occupancies = client.workers(aliases, cooldown_minutes)
    except GeminiBridgeError as exc:
        _fail(exc)
    recommended = pick_ready(occupancies)
    if pick:
        _echo({"recommended_recipient": recommended})
        if recommended is None:
            ctx.exit(EXIT_PENDING)
        return
    _echo(
        {
            "workers": [_occupancy_payload(item) for item in occupancies],
            "recommended_recipient": recommended,
            "cooldown_minutes": cooldown_minutes,
            "checked_at": _iso(datetime.now(UTC)),
        }
    )


@cli.command()
@click.option(
    "--src",
    "srcs",
    multiple=True,
    required=True,
    type=click.Path(exists=True),
    help="Source file or folder to pack (repeatable).",
)
@click.option(
    "--out",
    required=True,
    help="Output folder: must not exist or must be empty.",
)
@click.option(
    "--source-label",
    default=None,
    help="Manifest source value for every copied file (default: origin).",
)
@click.option(
    "--window",
    default=None,
    help="Manifest window value for every copied file (default: empty).",
)
@click.option(
    "--skip-check",
    "skip_checks",
    multiple=True,
    type=click.Choice(PACK_CHECK_NAMES),
    help="Waive one named pack check (repeatable).",
)
@click.pass_context
def pack(ctx, srcs, out, source_label, window, skip_checks):
    """Flatten source files into one data folder with a manifest."""
    try:
        summary = pack_bundle(
            srcs,
            out,
            source_label=source_label,
            window=window,
            skip=skip_checks,
        )
    except PackUsageError as exc:
        raise click.UsageError(str(exc)) from None
    except PackError as exc:
        _fail(exc)
    _echo(summary)
    if summary["state"] != "ok":
        ctx.exit(EXIT_ERROR)


def _wait_fetch_fields(out):
    out_path = Path(out)
    if out_path.is_dir():
        files = sorted(
            (path for path in out_path.rglob("*") if path.is_file()),
            key=lambda path: path.relative_to(out_path).as_posix(),
        )
    else:
        files = []
    outputs = []
    for path in files[:WAIT_MAX_OUTPUTS]:
        outputs.append(
            {
                "name": path.relative_to(out_path).as_posix(),
                "path": str(path),
                "size_bytes": path.stat().st_size,
            }
        )
    return {
        "local_dir": out,
        "result_path": str(out_path / "result.json"),
        "outputs": outputs,
        "outputs_total": len(files),
        "outputs_truncated": len(files) > WAIT_MAX_OUTPUTS,
    }


@cli.command()
@click.argument("job_id")
@click.option(
    "--poll-seconds",
    type=click.FloatRange(min=0, min_open=True),
    default=20.0,
    show_default=True,
    help="Seconds between status checks.",
)
@click.option(
    "--timeout-minutes",
    type=click.FloatRange(min=0, min_open=True),
    default=30.0,
    show_default=True,
    help="Stop waiting after this many minutes.",
)
@click.option(
    "--rewake-after-minutes",
    type=click.FloatRange(min=0, min_open=True),
    default=None,
    help=(
        "Re-send the wake when the job is still queued this many minutes after "
        "its last wake (a busy worker drops wakes). Off by default."
    ),
)
@click.option(
    "--max-wakes",
    type=click.IntRange(min=1),
    default=3,
    show_default=True,
    help="Stop re-waking once the job's wake log holds this many wakes.",
)
@click.option(
    "--recipient",
    default=None,
    help="Email recipient for re-wakes (overrides GEMINI_BRIDGE_WAKE_RECIPIENT).",
)
@click.option(
    "--fetch",
    "fetch_outputs",
    is_flag=True,
    help=(
        "Fetch outputs of an ok job into --out "
        "(implied automatically when --out is set)."
    ),
)
@click.option(
    "--out",
    default=None,
    help=(
        "Local folder to download outputs into when the job succeeds (implies --fetch)."
    ),
)
@click.option(
    "--cleanup",
    is_flag=True,
    help="Remove the job from Drive after downloading outputs into --out.",
)
@click.pass_context
def wait(
    ctx,
    job_id,
    poll_seconds,
    timeout_minutes,
    rewake_after_minutes,
    max_wakes,
    recipient,
    fetch_outputs,
    out,
    cleanup,
):
    """Poll a job until it finishes or times out; optionally fetch outputs."""
    should_fetch = bool(fetch_outputs or out)
    if fetch_outputs and not out:
        raise click.UsageError("--fetch requires --out DIR")
    if cleanup and not should_fetch:
        raise click.UsageError("--cleanup requires --out DIR")
    rewake = rewake_after_minutes is not None
    resolved_recipient = _resolve_recipient(ctx, recipient)
    if rewake:
        _require_recipient(ctx, "wait --rewake-after-minutes", resolved_recipient)

    start = time.monotonic()
    deadline = start + timeout_minutes * 60
    polls = 0
    rewakes = 0
    wakes = None
    timed_out = False
    waited = 0.0
    try:
        client = _build_client(ctx, wake=rewake, recipient=resolved_recipient)
        while True:
            if rewake:
                job_status, rewoken, wake_count = client.rewake_if_stale(
                    job_id, rewake_after_minutes, max_wakes
                )
                if rewoken:
                    rewakes += 1
                wakes = wake_count
            else:
                job_status = client.status(job_id)
            polls += 1
            now = time.monotonic()
            waited = now - start
            click.echo(
                f"wait {job_id}: {job_status.state} after "
                f"{int(round(waited))}s (poll {polls})",
                err=True,
            )
            if job_status.state in ("ok", "error", "not_found"):
                break
            if now >= deadline:
                timed_out = True
                break
            time.sleep(min(poll_seconds, deadline - now))
        state = job_status.state
        if state == "not_found":
            payload = _status_payload(
                job_id,
                "not_found",
                error=f"job {job_id} not found under {client.config.remote_root}",
            )
        elif state in ("queued", "running"):
            payload = _status_payload(
                job_id,
                state,
                started_at=job_status.started_at,
                updated_at=job_status.updated_at,
                worker=job_status.worker,
                age_seconds=job_status.age_seconds,
            )
        else:
            result = job_status.result
            payload = _status_payload(
                job_id, result.status, summary=result.summary, error=result.error
            )
        payload |= {
            "polls": polls,
            "waited_seconds": int(round(waited)),
            "timed_out": timed_out,
        }
        if rewake:
            payload |= {"rewakes": rewakes, "wakes": wakes}
        if should_fetch and state == "ok":
            client.fetch(job_id, out)
            if cleanup:
                client.cleanup(job_id)
            payload |= _wait_fetch_fields(out)
    except MissingOutputError as exc:
        _fail(exc, job_id=job_id, extras={"missing_outputs": exc.missing})
    except GeminiBridgeError as exc:
        _fail(exc, job_id=job_id)
    _echo(payload)
    if state == "not_found":
        ctx.exit(EXIT_NOT_FOUND)
    if state == "error":
        ctx.exit(EXIT_ERROR)
    if timed_out:
        ctx.exit(EXIT_PENDING)


def main():
    cli()


if __name__ == "__main__":
    main()
