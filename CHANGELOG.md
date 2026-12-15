# Changelog

## 0.1.1 (2026-12-15)

### Initial Public Release

- Google Drive data plane (`DriveTransport`, `build_drive_client`) and Gmail wake trigger (`GmailWake`) over first-party Google APIs using user-supplied `authorized_user` OAuth credentials.
- Frozen schema `1.0` wire contract (`spec.json`, `status.json`, `result.json`, `wakes.json`) and worker standing prompt v2.1.
- CLI commands: `pack`, `check`, `submit`, `status`, `wait`, `wake`, `fetch`, `cleanup`, and `gc`, each emitting one structured JSON object on stdout with frozen exit codes.
- Pre-upload offline bundle checks (`unique-names`, `manifest`, `size`, `secrets`, `outputs-named`).
- Google Docs/Sheets fallback export on `fetch` and missing expected-output validation.
- Documentation, SVG architecture/sequence/CLI diagrams, setup guide, worker-pool guide, Airflow CLI integration guide, runnable `examples/eval-grading/` job, and `skills/gemini-bridge-job/` agent skill.
