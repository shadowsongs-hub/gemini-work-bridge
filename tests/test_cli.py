"""CLI tests: CliRunner with ``build_drive_client`` patched to a fake client."""

import json
import re
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from click.testing import CliRunner
from fakes import (
    DUMMY_USER_INFO,
    FakeDriveService,
    FakeGmailService,
    drive_client,
    result_text,
)

from gemini_work_bridge.bundle_check import CHECK_NAMES
from gemini_work_bridge.cli.main import (
    EXIT_ERROR,
    EXIT_NOT_FOUND,
    EXIT_OK,
    EXIT_PENDING,
    cli,
)
from gemini_work_bridge.client import GeminiBridgeClient
from gemini_work_bridge.errors import DriveAmbiguityError
from gemini_work_bridge.google_api.gmail import GmailApi
from gemini_work_bridge.wake import GmailWake

MODULE = "gemini_work_bridge.cli.main"
RECIPIENT = "rcpt@example.com"
STATUS_KEYS = {
    "job_id",
    "state",
    "summary",
    "error",
    "started_at",
    "updated_at",
    "worker",
    "age_seconds",
}


def _last_json(result):
    """Assert stdout carries exactly one line and return it parsed as JSON."""
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    assert len(lines) == 1, result.stdout
    payload = json.loads(lines[-1])
    assert isinstance(payload, dict), payload
    return payload


def _status_text(job_id="job-1"):
    return json.dumps(
        {
            "schema_version": "1.0",
            "job_id": job_id,
            "state": "running",
            "started_at": datetime.now(UTC).isoformat(),
            "worker": "scheduled-task-1",
        }
    )


def _env(tmp_path):
    creds = tmp_path / "creds.json"
    creds.write_text(json.dumps(DUMMY_USER_INFO))
    return {"GEMINI_BRIDGE_GOOGLE_CREDENTIALS": str(creds)}


def _real_client_and_gmail(service):
    _client, transport = drive_client(service)
    gmail = FakeGmailService()
    client = GeminiBridgeClient(
        transport.config,
        transport=transport,
        waker=GmailWake(GmailApi(gmail), recipient=RECIPIENT),
    )
    return client, gmail


def _data_dir(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    (data_dir / "a.csv").write_text("id\n1\n")
    return data_dir


def _job_003_data_dir(tmp_path):
    """A multi-folder bundle shape: db tables, prompts and a manifest of transcripts."""
    data_dir = tmp_path / "job-003"
    for index in range(3):
        path = data_dir / "db" / f"table{index}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("id\n1\n")
    for index in range(5):
        path = data_dir / "prompts" / f"prompt{index}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# prompt\n")
    placeholder = '{"private_key_pem": "-----BEGIN RSA PRIVATE KEY-----..."}\n'
    names = []
    for index in range(97):
        name = f"w{index:02d}.jsonl"
        names.append(name)
        path = data_dir / "transcripts" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(placeholder)
    (data_dir / "transcripts_manifest.csv").write_text(
        "name\n" + "\n".join(names) + "\n"
    )
    return data_dir


def _dup_data_dir(tmp_path):
    """A bundle whose two files share a basename after a case fold."""
    data_dir = tmp_path / "dup"
    (data_dir / "a").mkdir(parents=True)
    (data_dir / "b").mkdir(parents=True)
    (data_dir / "a" / "transcript.jsonl").write_text("{}\n")
    (data_dir / "b" / "Transcript.jsonl").write_text("{}\n")
    return data_dir


def test_cli_submit_wakes_and_defaults_job_id(tmp_path):
    runner = CliRunner()
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, gmail = _real_client_and_gmail(service)
    env = {**_env(tmp_path), "GEMINI_BRIDGE_WAKE_RECIPIENT": RECIPIENT}

    with patch(f"{MODULE}.build_drive_client", return_value=client) as build:
        result = runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "csv summary",
                "--prompt",
                "summarise",
            ],
            env=env,
        )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert re.fullmatch(r"\d{8}-csv-summary-[0-9a-f]{8}", payload["job_id"])
    assert payload["state"] == "staged"
    assert payload["woken"] is True
    assert payload["waived"] == []
    assert gmail.sent and gmail.sent[0]["subject"].endswith(payload["job_id"])
    assert gmail.sent[0]["to"] == RECIPIENT
    build.assert_called_once()

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        result = runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "csv summary",
                "--prompt",
                "summarise",
                "--job-id",
                "fixed-job-2",
                "--no-wake",
            ],
            env=env,
        )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["job_id"] == "fixed-job-2"
    assert payload["woken"] is False
    assert len(gmail.sent) == 1


def test_cli_usage_errors(tmp_path):
    runner = CliRunner()
    data_dir = _data_dir(tmp_path)
    env = _env(tmp_path)
    prompt_file = tmp_path / "prompt.txt"
    prompt_file.write_text("do it")

    both = runner.invoke(
        cli,
        [
            "submit",
            "--data-dir",
            str(data_dir),
            "--task-type",
            "t",
            "--prompt",
            "p",
            "--prompt-file",
            str(prompt_file),
        ],
        env=env,
    )
    assert both.exit_code == 2

    neither = runner.invoke(
        cli,
        ["submit", "--data-dir", str(data_dir), "--task-type", "t"],
        env=env,
    )
    assert neither.exit_code == 2

    no_creds = runner.invoke(cli, ["status", "job-1"], env={})
    assert no_creds.exit_code == 2

    # a wake with no recipient is a usage error that names the env var
    no_recipient = runner.invoke(
        cli,
        [
            "submit",
            "--data-dir",
            str(data_dir),
            "--task-type",
            "t",
            "--prompt",
            "p",
        ],
        env={**env, "GEMINI_BRIDGE_WAKE_RECIPIENT": ""},
    )
    assert no_recipient.exit_code == 2
    assert "GEMINI_BRIDGE_WAKE_RECIPIENT" in no_recipient.output
    assert "you+gemini-bridge@gmail.com" in no_recipient.output

    # --no-wake skips the recipient requirement entirely
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        no_wake = runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--no-wake",
            ],
            env={**env, "GEMINI_BRIDGE_WAKE_RECIPIENT": ""},
        )
    assert no_wake.exit_code == 0, no_wake.output

    negative_cooldown = runner.invoke(
        cli, ["workers", "--cooldown-minutes", "-1"], env=env
    )
    assert negative_cooldown.exit_code == 2
    assert negative_cooldown.stdout == ""
    assert "--cooldown-minutes" in negative_cooldown.output


def test_cli_status_not_found_then_pending(tmp_path):
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    out_dir = tmp_path / "out"

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        missing = runner.invoke(cli, ["status", "job-1"], env=env)
    assert missing.exit_code == EXIT_NOT_FOUND, missing.output
    missing_payload = _last_json(missing)
    assert set(missing_payload) == STATUS_KEYS
    assert missing_payload["state"] == "not_found"
    assert "not found under gemini-bridge" in missing_payload["error"]
    assert missing.stderr == ""

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        submitted = runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )
    assert submitted.exit_code == 0, submitted.output

    # staged but not claimed: queued, exit 3
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        queued = runner.invoke(cli, ["status", "job-1"], env=env)
    assert queued.exit_code == EXIT_PENDING, queued.output
    queued_payload = _last_json(queued)
    assert set(queued_payload) == STATUS_KEYS
    assert queued_payload["state"] == "queued"
    assert queued_payload["started_at"] is None

    # the worker claims it: running, exit 3, with the claim fields
    job_folder = service.folder_id_at("gemini-bridge/outbox/job-1")
    service.add_file("status.json", job_folder, _status_text())
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        running = runner.invoke(cli, ["status", "job-1"], env=env)
        no_fetch = runner.invoke(
            cli, ["fetch", "job-1", "--out", str(out_dir)], env=env
        )
    assert running.exit_code == EXIT_PENDING, running.output
    running_payload = _last_json(running)
    assert set(running_payload) == STATUS_KEYS
    assert running_payload["state"] == "running"
    assert running_payload["started_at"] is not None
    assert running_payload["worker"] == "scheduled-task-1"
    assert isinstance(running_payload["age_seconds"], int)
    assert no_fetch.exit_code == EXIT_PENDING, no_fetch.output
    assert _last_json(no_fetch)["state"] == "running"

    # the worker fails: error, exit 1
    service.add_file("result.json", job_folder, result_text(status="error"))
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        failed = runner.invoke(cli, ["status", "job-1"], env=env)
    assert failed.exit_code == EXIT_ERROR, failed.output
    failed_payload = _last_json(failed)
    assert set(failed_payload) == STATUS_KEYS
    assert failed_payload["state"] == "error"
    assert failed_payload["error"] == "boom"

    # a finished ok job: exit 0, summary set
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-2",
                "--no-wake",
            ],
            env=env,
        )
    job2_folder = service.folder_id_at("gemini-bridge/outbox/job-2")
    service.add_file("result.json", job2_folder, result_text("job-2", status="ok"))
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        ok = runner.invoke(cli, ["status", "job-2"], env=env)
    assert ok.exit_code == EXIT_OK, ok.output
    ok_payload = _last_json(ok)
    assert set(ok_payload) == STATUS_KEYS
    assert ok_payload["state"] == "ok"
    assert ok_payload["summary"] == "done"


def test_cli_fetch_cleanup_and_ambiguity(tmp_path):
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    out_dir = tmp_path / "out"

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )

    # seed an error result, then fetch --cleanup must download, clean, exit 1
    job_folder = service.folder_id_at("gemini-bridge/outbox/job-1")
    service.add_file("result.json", job_folder, result_text(status="error"))

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        fetched = runner.invoke(
            cli,
            ["fetch", "job-1", "--out", str(out_dir), "--cleanup"],
            env=env,
        )
    assert fetched.exit_code == EXIT_ERROR, fetched.output
    assert _last_json(fetched)["local_dir"] == str(out_dir)
    assert (out_dir / "result.json").is_file()
    paths_after = service.paths()
    assert "gemini-bridge/inbox/job-1" not in paths_after
    assert "gemini-bridge/outbox/job-1" not in paths_after

    # fetch of an unknown job reports not_found with exit 4
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        unknown = runner.invoke(
            cli, ["fetch", "ghost", "--out", str(out_dir / "ghost")], env=env
        )
    assert unknown.exit_code == EXIT_NOT_FOUND, unknown.output
    assert _last_json(unknown)["state"] == "not_found"

    class _AmbiguousClient:
        def status(self, job_id):
            raise DriveAmbiguityError(
                "gemini-bridge/inbox/job-1", "inbox", "root", ["a", "b"]
            )

    with patch(f"{MODULE}.build_drive_client", return_value=_AmbiguousClient()):
        ambiguous = runner.invoke(cli, ["status", "job-1"], env=env)
    assert ambiguous.exit_code == EXIT_ERROR


def test_cli_fetch_missing_expected_output(tmp_path):
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    out_dir = tmp_path / "out"

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        submitted = runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "produce summary.md",
                "--expected-output",
                "summary.md:md",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )
    assert submitted.exit_code == EXIT_OK, submitted.output
    job_folder = service.folder_id_at("gemini-bridge/outbox/job-1")
    service.add_file("result.json", job_folder, result_text("job-1", status="ok"))

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        missing = runner.invoke(
            cli,
            ["fetch", "job-1", "--out", str(out_dir), "--cleanup"],
            env=env,
        )

    assert missing.exit_code == EXIT_ERROR, missing.output
    payload = _last_json(missing)
    assert payload["job_id"] == "job-1"
    assert payload["missing_outputs"] == ["summary.md"]
    assert "summary.md" in payload["error"]
    # cleanup follows fetch in the try block, so a missing output leaves the job.
    paths = service.paths()
    assert "gemini-bridge/inbox/job-1" in paths
    assert "gemini-bridge/outbox/job-1" in paths


class _FailingClient:
    """A client whose every operation fails like a transport error."""

    def _raise(self, *args, **kwargs):
        raise DriveAmbiguityError("gemini-bridge/inbox/job-1", "inbox", "root", ["a"])

    status = submit = fetch = cleanup = gc = wake = _raise


@pytest.mark.parametrize(
    ("args", "job_id"),
    [
        (["status", "job-1"], "job-1"),
        (["cleanup", "job-1"], "job-1"),
        (["gc"], None),
    ],
)
def test_cli_error_prints_one_json_object(tmp_path, args, job_id):
    runner = CliRunner()

    with patch(f"{MODULE}.build_drive_client", return_value=_FailingClient()):
        result = runner.invoke(cli, args, env=_env(tmp_path))

    assert result.exit_code == EXIT_ERROR, result.output
    payload = _last_json(result)
    assert payload["state"] == "error"
    assert "items named 'inbox'" in payload["error"]
    assert "items named 'inbox'" in result.stderr
    assert payload.get("job_id") == job_id


def test_cli_credentials_from_env_json(tmp_path):
    runner = CliRunner()
    creds_info = dict(DUMMY_USER_INFO)
    captured = {}

    def fake_build(config, wake=True):
        captured["config"] = config
        raise DriveAmbiguityError("gemini-bridge/inbox/job-1", "inbox", "root", ["a"])

    with patch(f"{MODULE}.build_drive_client", side_effect=fake_build):
        result = runner.invoke(
            cli,
            ["status", "job-1"],
            env={"GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON": json.dumps(creds_info)},
        )
    assert result.exit_code == EXIT_ERROR, result.output
    assert captured["config"].credentials_info == creds_info
    assert captured["config"].credentials_path is None

    # an invalid JSON value is a usage error that never echoes the value
    secret = '{"type": "authorized_user", "client_id": "SECRETMARKER123", oops'
    invalid = runner.invoke(
        cli,
        ["status", "job-1"],
        env={"GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON": secret},
    )
    assert invalid.exit_code == 2, invalid.output
    assert "SECRETMARKER123" not in invalid.stdout + invalid.stderr
    assert "valid JSON" in invalid.stderr

    # both credentials forms at once, and neither, are usage errors
    creds_path = tmp_path / "creds.json"
    creds_path.write_text(json.dumps(creds_info))
    both = runner.invoke(
        cli,
        ["status", "job-1"],
        env={
            "GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON": json.dumps(creds_info),
            "GEMINI_BRIDGE_GOOGLE_CREDENTIALS": str(creds_path),
        },
    )
    assert both.exit_code == 2, both.output
    assert json.dumps(creds_info) not in both.stdout + both.stderr
    assert "exactly one" in both.stderr

    neither = runner.invoke(cli, ["status", "job-1"], env={})
    assert neither.exit_code == 2, neither.output
    assert "GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON" in neither.stderr
    assert "--credentials" in neither.stderr


def test_cli_check_passes_without_credentials(tmp_path):
    runner = CliRunner()
    data_dir = _data_dir(tmp_path)
    prompt_file = tmp_path / "prompt.txt"
    prompt_file.write_text("summarise")

    result = runner.invoke(
        cli,
        ["check", "--data-dir", str(data_dir), "--prompt-file", str(prompt_file)],
        env={},
    )

    assert result.exit_code == EXIT_OK, result.output
    payload = _last_json(result)
    assert payload["state"] == "ok"
    assert payload["failures"] == []
    assert payload["waived"] == []
    assert set(payload["checks"]) == set(CHECK_NAMES)
    assert set(payload["checks"].values()) == {"pass"}


def test_cli_check_passes_job_003_shape(tmp_path):
    """TC1: `check` passes the real job 003 shape with no waivers or credentials."""
    runner = CliRunner()
    data_dir = _job_003_data_dir(tmp_path)

    result = runner.invoke(
        cli,
        [
            "check",
            "--data-dir",
            str(data_dir),
            "--prompt",
            "Write report.md and metrics.json for each transcript.",
            "--expected-output",
            "report.md:md",
            "--expected-output",
            "metrics.json:json",
        ],
        env={},
    )

    assert result.exit_code == EXIT_OK, result.output
    payload = _last_json(result)
    assert payload["state"] == "ok"
    assert payload["failures"] == []
    assert payload["waived"] == []
    assert set(payload["checks"]) == set(CHECK_NAMES)
    assert set(payload["checks"].values()) == {"pass"}


def test_cli_check_fails_and_waives(tmp_path):
    runner = CliRunner()
    data_dir = _dup_data_dir(tmp_path)
    prompt_file = tmp_path / "prompt.txt"
    prompt_file.write_text("p")

    failed = runner.invoke(
        cli,
        ["check", "--data-dir", str(data_dir), "--prompt-file", str(prompt_file)],
        env={},
    )
    assert failed.exit_code == EXIT_ERROR, failed.output
    payload = _last_json(failed)
    assert payload["state"] == "error"
    assert payload["error"] == "bundle check failed: unique-names"
    assert payload["failures"][0]["files"] == [
        "data/a/transcript.jsonl",
        "data/b/Transcript.jsonl",
    ]

    waived = runner.invoke(
        cli,
        [
            "check",
            "--data-dir",
            str(data_dir),
            "--prompt-file",
            str(prompt_file),
            "--skip-check",
            "unique-names",
        ],
        env={},
    )
    assert waived.exit_code == EXIT_OK, waived.output
    waived_payload = _last_json(waived)
    assert waived_payload["waived"] == ["unique-names"]
    assert waived_payload["checks"]["unique-names"] == "waived"

    bogus = runner.invoke(
        cli,
        [
            "check",
            "--data-dir",
            str(data_dir),
            "--prompt-file",
            str(prompt_file),
            "--skip-check",
            "bogus",
        ],
        env={},
    )
    assert bogus.exit_code == 2
    assert bogus.stdout.strip() == ""


def test_cli_check_never_prints_the_secret(tmp_path):
    runner = CliRunner()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    token = "ghp_" + "A" * 36
    (data_dir / "creds.txt").write_text(f"x\n{token}\n")
    prompt_file = tmp_path / "prompt.txt"
    prompt_file.write_text("p")

    result = runner.invoke(
        cli,
        ["check", "--data-dir", str(data_dir), "--prompt-file", str(prompt_file)],
        env={},
    )

    assert result.exit_code == EXIT_ERROR, result.output
    payload = _last_json(result)
    assert payload["error"] == "bundle check failed: secrets"
    failure = payload["failures"][0]
    assert failure["file"] == "data/creds.txt"
    assert failure["line"] == 2
    assert token not in result.stdout
    assert token not in result.stderr
    assert token not in json.dumps(payload)


def test_cli_submit_fails_bundle_check_before_upload(tmp_path):
    runner = CliRunner()
    data_dir = _dup_data_dir(tmp_path)
    env = _env(tmp_path)
    service = FakeDriveService()
    client, gmail = _real_client_and_gmail(service)

    with patch(f"{MODULE}.build_drive_client", return_value=client) as build:
        result = runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )

    assert result.exit_code == EXIT_ERROR, result.output
    payload = _last_json(result)
    assert payload["job_id"] == "job-1"
    assert payload["state"] == "error"
    assert payload["error"] == "bundle check failed: unique-names"
    assert payload["failures"]
    build.assert_not_called()
    assert gmail.sent == []
    assert all("inbox/job-1" not in path for path in service.paths())


def test_cli_submit_skip_check_uploads(tmp_path):
    runner = CliRunner()
    data_dir = _dup_data_dir(tmp_path)
    env = _env(tmp_path)
    service = FakeDriveService()
    client, gmail = _real_client_and_gmail(service)

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        result = runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-2",
                "--no-wake",
                "--skip-check",
                "unique-names",
            ],
            env=env,
        )

    assert result.exit_code == EXIT_OK, result.output
    payload = _last_json(result)
    assert payload["state"] == "staged"
    assert payload["waived"] == ["unique-names"]
    assert gmail.sent == []
    assert "gemini-bridge/inbox/job-2" in service.paths()


def test_cli_wake_and_status_rewake(tmp_path):
    """wake: 4 when missing, 0 when queued, 1 once finished; status re-wakes."""
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, gmail = _real_client_and_gmail(service)

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        no_recipient = runner.invoke(cli, ["wake", "job-1"], env=env)
        missing = runner.invoke(
            cli, ["--recipient", RECIPIENT, "wake", "job-1"], env=env
        )
    assert no_recipient.exit_code == 2
    assert missing.exit_code == EXIT_NOT_FOUND, missing.output
    assert _last_json(missing)["woken"] is False

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            ["submit", "--data-dir", str(data_dir), "--task-type", "t"]
            + ["--prompt", "p", "--job-id", "job-1", "--no-wake"],
            env=env,
        )
        # no wake log yet, so the first status poke re-wakes at once
        poked = runner.invoke(
            cli,
            ["--recipient", RECIPIENT, "status", "job-1"]
            + ["--rewake-after-minutes", "10"],
            env=env,
        )
        woken = runner.invoke(cli, ["--recipient", RECIPIENT, "wake", "job-1"], env=env)
    assert poked.exit_code == EXIT_PENDING, poked.output
    poked_payload = _last_json(poked)
    assert set(poked_payload) == STATUS_KEYS | {"rewoken", "wakes"}
    assert (poked_payload["rewoken"], poked_payload["wakes"]) == (True, 1)
    assert woken.exit_code == 0, woken.output
    assert _last_json(woken)["wakes"] == 2
    assert len(gmail.sent) == 2

    job_folder = service.folder_id_at("gemini-bridge/outbox/job-1")
    service.add_file("result.json", job_folder, result_text("job-1"))
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        finished = runner.invoke(
            cli, ["--recipient", RECIPIENT, "wake", "job-1"], env=env
        )
    assert finished.exit_code == 1, finished.output
    assert "nothing to wake" in _last_json(finished)["error"]
    assert len(gmail.sent) == 2


class _FakeClock:
    """A fake monotonic clock; sleep advances time and runs callbacks."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []
        self.callbacks = []

    def monotonic(self):
        return self.now

    def on_sleep(self, callback):
        self.callbacks.append(callback)

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds
        for callback in self.callbacks:
            callback()


def _patched_clock(clock):
    return (
        patch(f"{MODULE}.time.sleep", clock.sleep),
        patch(f"{MODULE}.time.monotonic", clock.monotonic),
    )


def test_cli_wait_polls_until_ok(tmp_path):
    """TC1: queued, then running, then ok after two sleeps; one log per poll."""
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )
    job_folder = service.folder_id_at("gemini-bridge/outbox/job-1")
    clock = _FakeClock()
    steps = {"count": 0}

    def mutate():
        steps["count"] += 1
        if steps["count"] == 1:
            service.add_file("status.json", job_folder, _status_text("job-1"))
        elif steps["count"] == 2:
            service.add_file("result.json", job_folder, result_text("job-1"))

    clock.on_sleep(mutate)
    sleep_patch, monotonic_patch = _patched_clock(clock)
    with (
        patch(f"{MODULE}.build_drive_client", return_value=client),
        sleep_patch,
        monotonic_patch,
    ):
        result = runner.invoke(cli, ["wait", "job-1"], env=env)

    assert result.exit_code == EXIT_OK, result.output
    payload = _last_json(result)
    assert set(payload) == STATUS_KEYS | {
        "polls",
        "waited_seconds",
        "timed_out",
    }
    assert payload["state"] == "ok"
    assert payload["summary"] == "done"
    assert payload["polls"] == 3
    assert payload["timed_out"] is False
    assert payload["waited_seconds"] == 40
    log_lines = [
        line for line in result.stderr.splitlines() if line.startswith("wait job-1:")
    ]
    assert len(log_lines) == 3
    assert "queued" in log_lines[0] and "(poll 1)" in log_lines[0]
    assert "running" in log_lines[1] and "(poll 2)" in log_lines[1]
    assert "ok" in log_lines[2] and "(poll 3)" in log_lines[2]


def test_cli_wait_error_and_not_found(tmp_path):
    """TC2 and TC3: error result exits 1; unknown job exits 4 after one poll."""
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    clock = _FakeClock()
    sleep_patch, monotonic_patch = _patched_clock(clock)

    with (
        patch(f"{MODULE}.build_drive_client", return_value=client),
        sleep_patch,
        monotonic_patch,
    ):
        missing = runner.invoke(cli, ["wait", "ghost"], env=env)
    assert missing.exit_code == EXIT_NOT_FOUND, missing.output
    missing_payload = _last_json(missing)
    assert missing_payload["state"] == "not_found"
    assert missing_payload["polls"] == 1
    assert "not found under gemini-bridge" in missing_payload["error"]

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )
    job_folder = service.folder_id_at("gemini-bridge/outbox/job-1")
    service.add_file("result.json", job_folder, result_text(status="error"))
    with (
        patch(f"{MODULE}.build_drive_client", return_value=client),
        sleep_patch,
        monotonic_patch,
    ):
        failed = runner.invoke(cli, ["wait", "job-1"], env=env)
    assert failed.exit_code == EXIT_ERROR, failed.output
    failed_payload = _last_json(failed)
    assert failed_payload["state"] == "error"
    assert failed_payload["error"] == "boom"
    assert failed_payload["polls"] == 1
    assert failed_payload["timed_out"] is False


def test_cli_wait_times_out_at_deadline(tmp_path):
    """TC4: running until the timeout exits 3 with no sleep past the deadline."""
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )
    job_folder = service.folder_id_at("gemini-bridge/outbox/job-1")
    service.add_file("status.json", job_folder, _status_text("job-1"))
    clock = _FakeClock()
    sleep_patch, monotonic_patch = _patched_clock(clock)
    with (
        patch(f"{MODULE}.build_drive_client", return_value=client),
        sleep_patch,
        monotonic_patch,
    ):
        result = runner.invoke(
            cli,
            [
                "wait",
                "job-1",
                "--timeout-minutes",
                "1",
                "--poll-seconds",
                "20",
            ],
            env=env,
        )

    assert result.exit_code == EXIT_PENDING, result.output
    payload = _last_json(result)
    assert payload["state"] == "running"
    assert payload["timed_out"] is True
    assert payload["started_at"] is not None
    assert payload["worker"] == "scheduled-task-1"
    assert payload["polls"] == 4
    assert payload["waited_seconds"] == 60
    assert clock.sleeps == [20.0, 20.0, 20.0]
    assert clock.now == 60.0


def test_cli_wait_rewake_counts_and_recipient(tmp_path):
    """TC5: re-wake sends stop at max-wakes; counts match; no recipient is 2."""
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, gmail = _real_client_and_gmail(service)
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )
    clock = _FakeClock()

    def age_wake_log():
        for item in service.items.values():
            if item["name"] == "wakes.json" and not item["trashed"]:
                data = json.loads(item["data"].decode())
                old = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
                data["wakes"] = [old for _ in data["wakes"]]
                item["data"] = json.dumps(data).encode()

    clock.on_sleep(age_wake_log)
    sleep_patch, monotonic_patch = _patched_clock(clock)
    with (
        patch(f"{MODULE}.build_drive_client", return_value=client),
        sleep_patch,
        monotonic_patch,
    ):
        no_recipient = runner.invoke(
            cli,
            ["wait", "job-1", "--rewake-after-minutes", "5"],
            env=env,
        )
    assert no_recipient.exit_code == 2

    with (
        patch(f"{MODULE}.build_drive_client", return_value=client),
        sleep_patch,
        monotonic_patch,
    ):
        result = runner.invoke(
            cli,
            [
                "--recipient",
                RECIPIENT,
                "wait",
                "job-1",
                "--rewake-after-minutes",
                "5",
                "--max-wakes",
                "3",
                "--timeout-minutes",
                "1",
                "--poll-seconds",
                "20",
            ],
            env=env,
        )

    assert result.exit_code == EXIT_PENDING, result.output
    payload = _last_json(result)
    assert payload["state"] == "queued"
    assert payload["rewakes"] == 3
    assert payload["wakes"] == 3
    assert payload["rewakes"] == len(gmail.sent)
    assert payload["timed_out"] is True


def test_cli_wait_transport_error_on_later_poll(tmp_path):
    """TC6: a transport error on poll 2 fails at once with one JSON object."""
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )
    clock = _FakeClock()

    def break_drive():
        service.list_error = DriveAmbiguityError(
            "gemini-bridge/inbox/job-1", "inbox", "root", ["a", "b"]
        )

    clock.on_sleep(break_drive)
    sleep_patch, monotonic_patch = _patched_clock(clock)
    with (
        patch(f"{MODULE}.build_drive_client", return_value=client),
        sleep_patch,
        monotonic_patch,
    ):
        result = runner.invoke(cli, ["wait", "job-1"], env=env)

    assert result.exit_code == EXIT_ERROR, result.output
    payload = _last_json(result)
    assert payload["state"] == "error"
    assert "items named 'inbox'" in payload["error"]


def test_cli_wait_fetch_lists_outputs_without_bodies(tmp_path):
    """TC1: wait --fetch pulls an ok job and lists output metadata only."""
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )
    job_folder = service.folder_id_at("gemini-bridge/outbox/job-1")
    body = "REPORT-BODY-TEXT"
    service.add_file("report.md", job_folder, body)
    service.add_file("result.json", job_folder, result_text("job-1"))
    out_dir = tmp_path / "out"

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        result = runner.invoke(
            cli,
            ["wait", "job-1", "--fetch", "--out", str(out_dir)],
            env=env,
        )

    assert result.exit_code == EXIT_OK, result.output
    payload = _last_json(result)
    assert payload["local_dir"] == str(out_dir)
    assert payload["result_path"] == str(out_dir / "result.json")
    assert payload["outputs_total"] == 2
    assert payload["outputs_truncated"] is False
    assert [entry["name"] for entry in payload["outputs"]] == [
        "report.md",
        "result.json",
    ]
    report = payload["outputs"][0]
    assert report["path"] == str(out_dir / "report.md")
    assert report["size_bytes"] == len(body)
    assert body not in result.stdout


def test_cli_wait_fetch_cleanup_and_error_job(tmp_path):
    """TC2: cleanup follows a good fetch; an error job is not pulled or cleaned."""
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )
    job_folder = service.folder_id_at("gemini-bridge/outbox/job-1")
    service.add_file("report.md", job_folder, "body")
    service.add_file("result.json", job_folder, result_text("job-1"))
    out_dir = tmp_path / "out"
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        result = runner.invoke(
            cli,
            ["wait", "job-1", "--fetch", "--out", str(out_dir), "--cleanup"],
            env=env,
        )
    assert result.exit_code == EXIT_OK, result.output
    paths_after = service.paths()
    assert "gemini-bridge/inbox/job-1" not in paths_after
    assert "gemini-bridge/outbox/job-1" not in paths_after

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-2",
                "--no-wake",
            ],
            env=env,
        )
    job2_folder = service.folder_id_at("gemini-bridge/outbox/job-2")
    service.add_file("result.json", job2_folder, result_text("job-2", "error"))
    out2 = tmp_path / "out2"
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        failed = runner.invoke(
            cli,
            ["wait", "job-2", "--fetch", "--out", str(out2), "--cleanup"],
            env=env,
        )
    assert failed.exit_code == EXIT_ERROR, failed.output
    assert _last_json(failed)["state"] == "error"
    assert not out2.exists()
    paths_after = service.paths()
    assert "gemini-bridge/inbox/job-2" in paths_after
    assert "gemini-bridge/outbox/job-2" in paths_after


def test_cli_wait_fetch_missing_expected_output(tmp_path):
    """TC3: a missing expected output exits 1 and does not clean up."""
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        submitted = runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "write report.md and metrics.json",
                "--expected-output",
                "metrics.json:json",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )
    assert submitted.exit_code == EXIT_OK, submitted.output
    job_folder = service.folder_id_at("gemini-bridge/outbox/job-1")
    service.add_file("result.json", job_folder, result_text("job-1"))
    out_dir = tmp_path / "out"
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        missing = runner.invoke(
            cli,
            ["wait", "job-1", "--fetch", "--out", str(out_dir), "--cleanup"],
            env=env,
        )

    assert missing.exit_code == EXIT_ERROR, missing.output
    assert _last_json(missing)["missing_outputs"] == ["metrics.json"]
    paths = service.paths()
    assert "gemini-bridge/inbox/job-1" in paths
    assert "gemini-bridge/outbox/job-1" in paths


def test_cli_wait_fetch_output_cap(tmp_path):
    """TC4: 150 pulled files list 100 entries with outputs_total 150."""
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--task-type",
                "t",
                "--prompt",
                "p",
                "--job-id",
                "job-1",
                "--no-wake",
            ],
            env=env,
        )
    job_folder = service.folder_id_at("gemini-bridge/outbox/job-1")
    service.add_file("result.json", job_folder, result_text("job-1"))
    for index in range(149):
        service.add_file(f"f{index:03d}.txt", job_folder, f"row-{index}")
    out_dir = tmp_path / "out"
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        result = runner.invoke(
            cli,
            ["wait", "job-1", "--fetch", "--out", str(out_dir)],
            env=env,
        )

    assert result.exit_code == EXIT_OK, result.output
    payload = _last_json(result)
    assert len(payload["outputs"]) == 100
    assert payload["outputs_total"] == 150
    assert payload["outputs_truncated"] is True


@pytest.mark.parametrize(
    "extra",
    [
        ["--fetch"],
        ["--cleanup"],
    ],
)
def test_cli_wait_fetch_usage_errors(tmp_path, extra):
    """TC5: --fetch/--cleanup without --out are usage errors."""
    runner = CliRunner()
    result = runner.invoke(cli, ["wait", "job-1", *extra], env={})
    assert result.exit_code == 2, result.output
    assert result.stdout.strip() == ""


def test_cli_submit_defaults_task_type_and_accepts_subcommand_recipient(tmp_path):
    """submit works without --task-type and accepts --recipient on the subcommand."""
    runner = CliRunner()
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    env = {**_env(tmp_path), "GEMINI_BRIDGE_WAKE_RECIPIENT": "default@example.com"}

    captured_configs = []

    def _capture_build(config, wake=True):
        captured_configs.append(config)
        return client

    with patch(f"{MODULE}.build_drive_client", side_effect=_capture_build):
        result = runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--prompt",
                "summarise",
                "--recipient",
                "worker-2@example.com",
            ],
            env=env,
        )
    assert result.exit_code == 0, result.output
    payload = _last_json(result)
    assert re.fullmatch(r"\d{8}-job-[0-9a-f]{8}", payload["job_id"])
    spec_data = json.loads(
        service.data_at(f"gemini-bridge/inbox/{payload['job_id']}/spec.json").decode()
    )
    assert spec_data["task_type"] == "job"
    assert captured_configs[0].recipient == "worker-2@example.com"


def test_cli_wake_accepts_subcommand_recipient(tmp_path):
    """wake accepts --recipient directly on the subcommand."""
    runner = CliRunner()
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    env = _env(tmp_path)

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--prompt",
                "p",
                "--job-id",
                "job-sub-rec",
                "--no-wake",
            ],
            env=env,
        )

    captured_configs = []

    def _capture_build(config, wake=True):
        captured_configs.append(config)
        return client

    with patch(f"{MODULE}.build_drive_client", side_effect=_capture_build):
        woken = runner.invoke(
            cli,
            ["wake", "job-sub-rec", "--recipient", "worker-3@example.com"],
            env={**env, "GEMINI_BRIDGE_WAKE_RECIPIENT": ""},
        )
    assert woken.exit_code == EXIT_OK, woken.output
    assert captured_configs[0].recipient == "worker-3@example.com"


def test_cli_wait_out_implies_fetch(tmp_path):
    """wait --out DIR fetches outputs without requiring --fetch."""
    runner = CliRunner()
    env = _env(tmp_path)
    data_dir = _data_dir(tmp_path)
    service = FakeDriveService()
    client, _gmail = _real_client_and_gmail(service)
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        runner.invoke(
            cli,
            [
                "submit",
                "--data-dir",
                str(data_dir),
                "--prompt",
                "p",
                "--job-id",
                "job-out-only",
                "--no-wake",
            ],
            env=env,
        )
    job_folder = service.folder_id_at("gemini-bridge/outbox/job-out-only")
    service.add_file("report.md", job_folder, "ok")
    service.add_file("result.json", job_folder, result_text("job-out-only"))
    out_dir = tmp_path / "out"

    with patch(f"{MODULE}.build_drive_client", return_value=client):
        result = runner.invoke(
            cli,
            ["wait", "job-out-only", "--out", str(out_dir), "--cleanup"],
            env=env,
        )
    assert result.exit_code == EXIT_OK, result.output
    payload = _last_json(result)
    assert payload["local_dir"] == str(out_dir)
    assert (out_dir / "report.md").read_text() == "ok"
    assert "gemini-bridge/inbox/job-out-only" not in service.paths()


def test_cli_wait_poll_seconds_must_be_positive(tmp_path):
    """TC7: --poll-seconds 0 is a usage error."""
    runner = CliRunner()
    result = runner.invoke(cli, ["wait", "job-1", "--poll-seconds", "0"], env={})
    assert result.exit_code == 2
    assert result.stdout.strip() == ""


def _worker_drive():
    service = FakeDriveService()
    root = service.add_folder("gemini-bridge")
    service.add_folder("inbox", root)
    service.add_folder("outbox", root)
    return service


def _add_worker_job(
    service, job_id, alias, *, wake_minutes_ago, result_minutes_ago=None, running=False
):
    """Seed a job: wake log naming *alias*, then status.json or result.json."""
    now = datetime.now(UTC)
    log = {
        "job_id": job_id,
        "wakes": [(now - timedelta(minutes=wake_minutes_ago)).isoformat()],
        "recipients": [alias],
    }
    job_inbox = service.add_folder(job_id, service.folder_id_at("gemini-bridge/inbox"))
    service.add_file("wakes.json", job_inbox, json.dumps(log))
    job_outbox = service.add_folder(
        job_id, service.folder_id_at("gemini-bridge/outbox")
    )
    if running:
        service.add_file("status.json", job_outbox, _status_text(job_id))
    if result_minutes_ago is not None:
        service.add_file(
            "result.json",
            job_outbox,
            result_text(job_id),
            modified=now - timedelta(minutes=result_minutes_ago),
        )


def _invoke_workers(tmp_path, service, args, extra_env=None):
    client, _transport = drive_client(service)
    env = {
        **_env(tmp_path),
        "GEMINI_BRIDGE_WORKERS": "",
        "GEMINI_BRIDGE_WAKE_RECIPIENT": "",
        **(extra_env or {}),
    }
    with patch(f"{MODULE}.build_drive_client", return_value=client):
        return CliRunner().invoke(cli, ["workers", *args], env=env)


def test_cli_workers_reports_occupancy_and_recommendation(tmp_path):
    service = _worker_drive()
    _add_worker_job(service, "job-w1", "w1", wake_minutes_ago=60, result_minutes_ago=5)

    result = _invoke_workers(tmp_path, service, ["--workers", "w1,w2"])

    assert result.exit_code == EXIT_OK, result.output
    payload = _last_json(result)
    assert set(payload) == {
        "workers",
        "recommended_recipient",
        "cooldown_minutes",
        "checked_at",
    }
    assert payload["cooldown_minutes"] == 20
    states = {item["recipient"]: item["state"] for item in payload["workers"]}
    assert states == {"w1": "cooling_down", "w2": "idle"}
    assert payload["recommended_recipient"] == "w2"


@pytest.mark.parametrize(
    ("w2_running", "exit_code", "recommended"),
    [
        pytest.param(False, EXIT_OK, "w2", id="idle-worker-picked"),
        pytest.param(True, EXIT_PENDING, None, id="all-busy-exit-3"),
    ],
)
def test_cli_workers_pick_exit_code(tmp_path, w2_running, exit_code, recommended):
    service = _worker_drive()
    _add_worker_job(service, "job-w1", "w1", wake_minutes_ago=60, result_minutes_ago=5)
    if w2_running:
        _add_worker_job(service, "job-w2", "w2", wake_minutes_ago=10, running=True)

    result = _invoke_workers(tmp_path, service, ["--workers", "w1,w2", "--pick"])

    assert result.exit_code == exit_code, result.output
    assert _last_json(result) == {"recommended_recipient": recommended}


@pytest.mark.parametrize(
    ("args", "extra_env", "expected"),
    [
        pytest.param(
            ["--workers", "a,b", "--workers", "c"], {}, ["a", "b", "c"], id="flags"
        ),
        pytest.param(
            ["--workers", "a"],
            {"GEMINI_BRIDGE_WORKERS": "x, y"},
            ["a"],
            id="flag-beats-env",
        ),
        pytest.param(
            [], {"GEMINI_BRIDGE_WORKERS": "x, y"}, ["x", "y"], id="env-workers"
        ),
        pytest.param(
            [], {"GEMINI_BRIDGE_WAKE_RECIPIENT": "z"}, ["z"], id="wake-recipient"
        ),
    ],
)
def test_cli_workers_resolves_aliases(tmp_path, args, extra_env, expected):
    result = _invoke_workers(tmp_path, _worker_drive(), args, extra_env)

    assert result.exit_code == EXIT_OK, result.output
    assert [item["recipient"] for item in _last_json(result)["workers"]] == expected
