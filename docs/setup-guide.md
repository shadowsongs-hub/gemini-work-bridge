# Setup guide

This guide sets up everything the bridge uses on the Google side: a Cloud
project with the right APIs, an OAuth client, a minted `authorized_user`
credential, the Gemini Spark task that acts as the worker, and a first job from
`examples/eval-grading/`.

## 1. Before you start

- A Google account that has the Gemini app, with Spark available in it.
- [`uv`](https://docs.astral.sh/uv/) installed, to run the minting script.
- The package itself, from a checkout or from git
  (`uv tool install git+https://github.com/shadowsongs-hub/gemini-work-bridge@gemini-work-bridge-v<version>`).
  See the README [Install](../README.md#install) section.

Each user creates their own OAuth client and token. The project ships no OAuth
client and no token; see [usage-and-terms.md](usage-and-terms.md).

## 2. Create a Google Cloud project

1. Open the [Google Cloud console](https://console.cloud.google.com/) and create
   a project (any name).
2. In **APIs & Services → Library**, enable:
   - the **Google Drive API**;
   - the **Gmail API**.

Both calls the bridge makes are first-party Google APIs, made with your own
credentials.

## 3. OAuth consent screen

In **APIs & Services → OAuth consent screen**:

1. User type: **External** (or **Internal** on a Google Workspace account, if
   the admin allows it).
2. Add yourself as a **Test user** while the app is in Testing.
3. Add the scopes `https://www.googleapis.com/auth/drive` and
   `https://www.googleapis.com/auth/gmail.send`.

> [!WARNING]
> In **Testing** mode Google expires the refresh token after 7 days, so the CLI
> stops working weekly and you must re-run the minting script. Either repeat the
> script weekly, or move the app to **In production** for personal use and accept
> the unverified-app warning. See
> [Refresh token expiration](https://developers.google.com/identity/protocols/oauth2#expiration).

## 4. OAuth client

In **APIs & Services → Credentials**:

1. Choose **Create credentials → OAuth client ID**.
2. Application type: **Desktop app**.
3. Download the client secret and save it as `client_secret.json` where only you
   can read it.

## 5. Mint `credentials.json`

Save this script as `mint_credentials.py` and run it with `uv`:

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
info["type"] = "authorized_user"  # the bridge accepts only this type
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(info))
os.chmod(out, 0o600)
print(f"wrote {out}")
```

```bash
uv run mint_credentials.py client_secret.json ~/.config/gemini-bridge/credentials.json
chmod 600 ~/.config/gemini-bridge/credentials.json
```

The script opens a browser for the consent flow, then writes the token file. It
prints only the path, never a token.

The `info["type"] = "authorized_user"` line is required: the Google client
library does not write a `type` key, and the bridge's credential loader accepts
only `authorized_user`.

The two scopes are:

- `https://www.googleapis.com/auth/drive` — not `drive.file`, because the worker
  creates its output files itself and `drive.file` would not let the CLI read
  them back.
- `https://www.googleapis.com/auth/gmail.send` — to send the wake message to your
  own address.

A service account will not work: it has no Drive storage quota and no mailbox.

## 6. Environment

```bash
export GEMINI_BRIDGE_GOOGLE_CREDENTIALS="$HOME/.config/gemini-bridge/credentials.json"
export GEMINI_BRIDGE_WAKE_RECIPIENT="you+gemini-bridge@gmail.com"
```

`GEMINI_BRIDGE_WAKE_RECIPIENT` is an alias on your own mailbox, so the wake
message arrives in the account the Spark task watches. There is no built-in
default. A scheduler that holds the credentials can pass the JSON text in
`GEMINI_BRIDGE_GOOGLE_CREDENTIALS_JSON` instead of the path; use exactly one of
the two forms.

## 7. Spark task

Create a scheduled Gemini Spark task in the Gemini app:

1. Open a chat with the Gemini app.
2. Send the message from
   [spark-monitor-prompt.md, "Create the task in chat"](spark-monitor-prompt.md#create-the-task-in-chat),
   with the trigger filter
   `to:you+gemini-bridge@gmail.com subject:"[gemini-bridge] job:"` and the full
   standing prompt from that page.
3. Check what Gemini saved: the filter must name your alias exactly, and the
   instructions must be the full standing prompt, not a summary.

![Scheduled Spark tasks in the Gemini app showing active workers and the saved v2.1 standing prompt](images/setup-spark-task.png)

## 8. Run the example

The example is `examples/eval-grading/`: a small JSONL grading job.

```bash
gemini-work-bridge check \
  --data-dir examples/eval-grading/data \
  --prompt-file examples/eval-grading/prompt.md \
  --expected-output grades.jsonl:jsonl

gemini-work-bridge --recipient "$GEMINI_BRIDGE_WAKE_RECIPIENT" submit \
  --data-dir examples/eval-grading/data \
  --task-type eval-grading \
  --prompt-file examples/eval-grading/prompt.md \
  --expected-output grades.jsonl:jsonl

gemini-work-bridge wait <job_id> --fetch --out out/
```

`check` runs the offline bundle checks and needs no credentials. `submit` stages
the job in Drive and sends the wake. `wait` polls until the job finishes and
pulls the outputs into `out/`; read `result_path` for the summary and metrics.
A pre-1.0 run usually finishes within a minute.

![Completed eval-grading run in the Gemini app showing Drive links to status.json, grades.jsonl and result.json alongside the saved worker prompt](images/example-spark-run.png)

## 9. Next

- [worker-pool.md](worker-pool.md) — run more than one worker.
- [airflow.md](airflow.md) — schedule jobs from Airflow.
- [usage-and-terms.md](usage-and-terms.md) — what the package does with your
  Google account, and what is your responsibility.
