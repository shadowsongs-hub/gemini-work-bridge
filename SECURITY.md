# Security policy

## Supported versions

The latest `0.x` release is supported. While the package is pre-1.0, a security
fix lands on `main` and goes out in the next release; older `0.x` versions are
not patched separately.

## Reporting a vulnerability

Use GitHub private vulnerability reporting — open the **Security** tab and
choose **Report a vulnerability**. That opens a private advisory visible only to
the maintainer. Please do not open a public issue with the details.

Please include, in the private channel:

- the version or commit you tested;
- what an attacker can do, and what they need to start;
- the shortest reproduction you have;
- any fix you already have in mind.

## Scope

Useful reports include, but are not limited to:

- a way to make the CLI or the client read or write outside the bridge root, or
  to escape the `inbox/` and `outbox/` layout;
- a credential that is logged, echoed in an error message or written to the
  repository;
- a way for a job's `spec.json` or a worker's `result.json` to be accepted with
  an invalid shape (a missing schema check, or a path that escapes its folder);
- a wake message that can be redirected to an address the user did not choose.

## Handling credentials

The credential loader accepts only an `authorized_user` OAuth JSON, and it never
logs a credential. The same rules apply to you:

- Keep the credentials file out of git, and readable only by you
  (`chmod 600`).
- Revoke the token in your Google account if it leaks, then create a new one.
- Never put a credential into a job's data folder: the worker reads everything
  under `data/`, and the output may be written back to Drive.

## Out of scope

- Google's own services and their terms; report those to Google.
- A finding that needs a credential the reporter already holds without any
  further impact.
