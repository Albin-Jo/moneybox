# Security Policy

Money Box is a **local-only, single-user** application. It runs on your own
machine, binds to `127.0.0.1` only, and never sends data anywhere. This shapes
both its threat model and how to report issues.

## Threat model (what the PIN does and does not protect)

- The PIN is stored as a **PBKDF2-SHA256** hash (200,000 iterations, random
  per-install salt) in `data/settings.json`. It is never stored in plain text.
- The server listens on `127.0.0.1:8477` only, so nothing else on your network
  can reach it. Sessions are held in memory and expire after 30 minutes idle.
- The PIN protects against **casual access** to a running app (someone glancing
  at your unlocked laptop). It is **not** designed to stop a determined attacker
  who already has your files: your financial data is stored as readable JSON in
  `data/`. For protection at rest, use **full-disk encryption** (BitLocker,
  FileVault, LUKS).
- Treat the `data/` folder (and any backup of it) as sensitive. Never commit it
  or upload it anywhere — it is git-ignored by default.

## Supported versions

This is a small project; only the latest version on the default branch is
supported. Please update before reporting an issue.

## Reporting a vulnerability

If you find a security issue, **please do not open a public GitHub issue.**

Instead, report it privately using GitHub's
[private vulnerability reporting](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)
("Report a vulnerability" under the repository's **Security** tab), or email the
maintainer at **albinjosephaj5@gmail.com**.

Please include:

- what the issue is and where in the code,
- steps to reproduce, and
- the impact you think it has.

Because this is a volunteer project, please allow a reasonable amount of time
for a response before any public disclosure.

## Out of scope

- The fact that `data/` is human-readable JSON — this is by design; use disk
  encryption.
- Attacks requiring the attacker to already have local file access or an
  unlocked session.
- Anything that would require adding a cloud/external service to fix (see
  [CONTRIBUTING.md](CONTRIBUTING.md) — the app is intentionally offline).
