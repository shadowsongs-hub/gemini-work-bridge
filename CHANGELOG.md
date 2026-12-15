# Changelog

## [0.1.2](https://github.com/shadowsongs-hub/gemini-work-bridge/compare/gemini-work-bridge-v0.1.1...gemini-work-bridge-v0.1.2) (2026-12-15)


### Features

* **cli:** make --task-type optional and streamline wait/recipient flags ([3422923](https://github.com/shadowsongs-hub/gemini-work-bridge/commit/342292328185803ccbe94643cde4aa7cdcfd670b))


### Bug Fixes

* **packaging:** remove deprecated License classifier for PEP 639 PyPI upload ([7ea6eaf](https://github.com/shadowsongs-hub/gemini-work-bridge/commit/7ea6eaf9cad79022643336481acc68a8732c0f09))


### Documentation

* explicitly state personal-use-only scope across README and guides ([5c8f98f](https://github.com/shadowsongs-hub/gemini-work-bridge/commit/5c8f98fa62a55d7361fbf05684be2b56f9d77c02))
* generalize Airflow to batch orchestrator in SVG diagrams ([#1](https://github.com/shadowsongs-hub/gemini-work-bridge/issues/1)) ([fbdf7fd](https://github.com/shadowsongs-hub/gemini-work-bridge/commit/fbdf7fdf35f5bd5425a11f15cf57caa6e828f8ca))
* install latest main in README quickstart instead of stale v0.1.1 tag ([b1bfe32](https://github.com/shadowsongs-hub/gemini-work-bridge/commit/b1bfe328788f82f350e8bd3d9c3c9db982aa54ed))
* mention multi-worker chat setup in 4-step quickstart and setup guide ([653f770](https://github.com/shadowsongs-hub/gemini-work-bridge/commit/653f77065ea26db9301e1a820985add36c9e22c9))
* slim README, add agent skill setup, and rename Spark to Gemini scheduled task ([56070d1](https://github.com/shadowsongs-hub/gemini-work-bridge/commit/56070d122fbba94821e176e55d529201890ec8ad))
* tighten setup guide for developer audience ([db483ed](https://github.com/shadowsongs-hub/gemini-work-bridge/commit/db483edc28a525f7d4eb4aee9b823a2c77243f7a))

## 0.1.1 (2026-12-15)

### Initial Public Release

- Google Drive data plane (`DriveTransport`, `build_drive_client`) and Gmail wake trigger (`GmailWake`) over first-party Google APIs using user-supplied `authorized_user` OAuth credentials.
- Frozen schema `1.0` wire contract (`spec.json`, `status.json`, `result.json`, `wakes.json`) and worker standing prompt v2.1.
- CLI commands: `pack`, `check`, `submit`, `status`, `wait`, `wake`, `fetch`, `cleanup`, and `gc`, each emitting one structured JSON object on stdout with frozen exit codes.
- Pre-upload offline bundle checks (`unique-names`, `manifest`, `size`, `secrets`, `outputs-named`).
- Google Docs/Sheets fallback export on `fetch` and missing expected-output validation.
- Documentation, SVG architecture/sequence/CLI diagrams, setup guide, worker-pool guide, Airflow CLI integration guide, runnable `examples/eval-grading/` job, and `skills/gemini-bridge-job/` agent skill.
