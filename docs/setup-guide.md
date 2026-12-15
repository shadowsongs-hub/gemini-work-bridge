# Setup guide

**Personal use only.** Assumes a developer environment with
[`uv`](https://docs.astral.sh/uv/) and your own Google account with
**Scheduled** tasks available in the Gemini app. Each user brings their own
OAuth credentials (BYOC — do not share tokens or run this as a team/multi-user
service; see [usage-and-terms.md](usage-and-terms.md)).

## 1. Google OAuth credentials

Create a **Desktop app** OAuth client in your own Google Cloud project with the
**Google Drive API** and **Gmail API** enabled, and download `client_secret.json`.

Key requirements:
- **Scopes:** `https://www.googleapis.com/auth/drive` (not `drive.file` — the
  worker creates the output files itself, so `drive.file` cannot read them back)
  and `https://www.googleapis.com/auth/gmail.send`.
- **No service accounts:** they have no Drive storage quota or Gmail mailbox.
- **Token expiry caveat:** in OAuth **Testing** mode Google expires refresh
  tokens after **7 days** (re-run the mint script weekly, or publish the OAuth
  app for personal use / Workspace internal).

Mint `~/.config/gemini-bridge/credentials.json` (`authorized_user` format — note
the required `"type": "authorized_user"` key, which `google-auth-oauthlib` does
not write by default):

```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["google-auth-oauthlib>=1.2,<2"]
# ///
"""Mint an authorized_user credentials.json for gemini-work-bridge."""

import json, os, sys
from pathlib import Path
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/gmail.send",
]
client_secret = sys.argv[1] if len(sys.argv) > 1 else "client_secret.json"
out = Path(
    sys.argv[2] if len(sys.argv) > 2 else "~/.config/gemini-bridge/credentials.json"
).expanduser()
creds = InstalledAppFlow.from_client_secrets_file(
    client_secret, SCOPES
).run_local_server(port=0)
info = json.loads(creds.to_json())
info["type"] = "authorized_user"  # required by gemini-work-bridge
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(info))
os.chmod(out, 0o600)
print(f"wrote {out}")
```

```bash
uv run mint_credentials.py client_secret.json ~/.config/gemini-bridge/credentials.json
```

## 2. Environment variables

```bash
export GEMINI_BRIDGE_GOOGLE_CREDENTIALS="$HOME/.config/gemini-bridge/credentials.json"
export GEMINI_BRIDGE_WAKE_RECIPIENT="you+gemini-bridge@gmail.com"
```

Use a Gmail `+` alias on your own mailbox so wake pings stay isolated from your
main inbox. For orchestrators/CI secrets, pass the raw JSON text in
`GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON` instead of the path (set exactly one).

## 3. Gemini scheduled task (1 or more workers)

The Gemini app currently creates Gmail-triggered scheduled tasks only through
chat (not a form). Open a new chat and send the setup message from
[worker-prompt.md](worker-prompt.md#create-the-task-in-chat) with:

- **Trigger filter:** `to:you+gemini-bridge@gmail.com subject:"[gemini-bridge] job:"`
- **Drive access:** read/write + create files in `My Drive/gemini-bridge`
- **Instructions:** the full standing prompt v2.1 (confirm Gemini did not summarize it)

**Adding more workers (parallel jobs or separate models):** open a new chat per
worker with its own Gmail `+` alias (e.g. `you+gemini-bridge-w2@gmail.com`,
`you+gemini-bridge-w3@gmail.com`) and the same Drive root, then route jobs to
it via `submit --recipient you+gemini-bridge-w2@gmail.com` (see
[worker-pool.md](worker-pool.md) for cooldown and capacity details).

![Scheduled tasks in the Gemini app showing active workers and the saved v2.1 standing prompt](images/setup-scheduled-task.png)

## 4. Verify with the example job

```bash
gemini-work-bridge submit \
  --data-dir examples/eval-grading/data \
  --prompt-file examples/eval-grading/prompt.md \
  --expected-output grades.jsonl:jsonl

gemini-work-bridge wait <job_id> --out out/
```

A small job usually finishes within a minute:

![Completed eval-grading run in the Gemini app showing Drive links to status.json, grades.jsonl and result.json alongside the saved worker prompt](images/example-task-run.png)

## Next

- [worker-pool.md](worker-pool.md) — run multiple scheduled tasks for separate workloads or models.
- [cli-reference.md](cli-reference.md) — `pack`, `check`, `wait`, exit codes, re-waking and env vars.
- [airflow.md](airflow.md) — call the bridge from an Airflow DAG.
