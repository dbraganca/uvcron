# 0003: Declared secrets are the source of truth

Date: 2026-11-16. Status: accepted.

## Context

`deploy` must push exactly the secrets a task reads, and should refuse to arm a schedule
until they exist ([ADR 0000](0000-phase0-spike-findings.md), finding 2). The plan said uvcron
would find those names by scanning the code for env var reads.

The spike's real task reads its four secrets through a small helper, `secret(name, ...)`,
that tries the environment and then the keychain. Scanning finds none of them. Helpers like
this are normal, and an agent would write one too.

## Decision

- The `[tool.uvcron.secrets]` table in the task header is the only list uvcron trusts for
  sync, gating and the secrets form. Each entry may carry `help`, `get` and `pattern`.
- `uvcron check` scans for literal reads (`os.environ["X"]`, `os.environ.get("X")`,
  `os.getenv("X")`) and warns `env_not_declared` for names the table doesn't list. It is a
  warning, not an error: plenty of env vars are not secrets, and scanning can't tell.
- Well-known runtime variables (`HOME`, `PATH`, `CI`, `GITHUB_*`, `RUNNER_*` and similar)
  are not reported.

## Consequences

- A secret missing from the table fails at runtime, not at deploy. The agent skill must
  tell agents to declare every secret, and `check` catches the common literal case.
- Non-secret config read from the environment (a dry-run flag, say) triggers a warning that
  can only be ignored for now. Revisit if this proves noisy in dogfooding.

## Revisit if

- Warnings on non-secret env vars become routine noise.
- Tasks routinely forget declarations that scanning could not have caught.

## Revisited (2026-11-18, dogfooding)

The first "revisit if" happened: 3 of the first 4 dogfood tasks read a dry-run flag from the
environment, and each got `env_not_declared` with a fix that was wrong for it. `check` now
warns only when the name looks like a secret: a `_`-separated part such as `TOKEN`, `KEY`,
`SECRET`, `PASSWORD`, `DSN`, `WEBHOOK` or `DATABASE`. Settings like `DRY_RUN` or
`LOG_LEVEL` are not reported. A secret with an unusual name is missed by the scan and fails
at run time, as any undeclared secret read through a helper already does. No new header
table for settings: it would be one more thing to declare, for no runtime benefit.
