# Usage and terms

`gemini-work-bridge` is intended for **personal, individual use only** on your
own Google account. It is a thin client over services you already have — do not
share credentials, resell access, or operate it as a commercial, team-shared,
or multi-tenant service. This page says what it uses, what it does not do, and
where your responsibility lies.

## What it uses

- **Google Drive API** — the data plane. The CLI creates
  `<root>/inbox/<job_id>/` and writes your files and a `spec.json` there, then
  reads `<root>/outbox/<job_id>/` for the outputs and a `result.json`. It talks
  to Drive with the OAuth client you created and the user token you completed
  the consent flow for.
- **Gmail API** — the wake signal. `submit` sends one message to your own
  address with the subject `[gemini-bridge] job:<job_id>`.
- **Gemini scheduled tasks** — the worker. A scheduled task you set up fires
  on that subject, reads the spec and the data from Drive, does the job with the
  LLM, and writes the outputs and `result.json` back to Drive.

Every call is a first-party Google API call made with your credentials. There is
no browser automation, no page scraping and no private or unofficial endpoint.

## What it does not do

- It does not call the paid Gemini API, and it holds no Gemini credential. The
  LLM work happens inside your Gemini app, under your own Gemini app quota and
  limits.
- It does not create, schedule or modify the scheduled task for you. You set that up
  in the Gemini app, following
  [worker-prompt.md](worker-prompt.md).
- It does not proxy your data anywhere else. Bytes move between your machine,
  your Drive and your Gemini app.

## Your responsibility

- **Google's terms.** Your use of Drive, Gmail and Gemini is governed by your
  agreement with Google. You are responsible for staying within it, including
  the Gemini app quota and rate limits that apply to your account.
- **The data you send.** You choose what goes into `inbox/<job_id>/data/`. Do
  not send data you are not allowed to give to the LLM, and do not send
  regulated or personal data you have not cleared for that use.
- **The credentials.** The `authorized_user` JSON is a bearer credential for
  your account. Keep it out of git, readable only by you, and revoke the token
  if it leaks.

## Several workers

Running several scheduled tasks (a worker pool) is for separating independent
workloads or models — for example, one task per job type or per model. The
measured ~20-minute cooldown per task is an operational constraint of how Gemini
runs scheduled tasks. It is not a rate limit to work around, and adding workers is not a
way to exceed the limits of your Google plan. See
[worker-pool.md](worker-pool.md).

## Personal and commercial plans

A personal Google account and a Google Workspace account are under different
terms. On Workspace, your administrator's settings and your organisation's
agreement govern Gemini and scheduled tasks, and may disable them. Check the terms of your
own plan before you send work data.

## Bring your own credentials (BYOC)

Each user creates their own OAuth client and token. The project ships no OAuth
client and no token. Do not share a token, and do not run the bridge on your
account for other people.

## Not affiliated with Google

This is an independent project. It is not affiliated with, endorsed by or
supported by Google. Google Drive, Gmail and Gemini are trademarks of Google
LLC.

## Not legal advice

This page describes how the package works. It is not legal advice, and it does
not decide whether your particular use complies with anything. If you need that
answer, ask a lawyer.
