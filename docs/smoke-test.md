# Release smoke test

Before each release, five requests go to a fresh coding agent that knows uvcron only through
its skill (`uvcron init` in a throwaway repo). A request passes when the agent gets to the
right outcome with no help beyond what a user would say. Phase 2's gate is 5 of 5.

Each run is safe by construction: the agent may not push, set secrets, send messages,
trigger runs or load a launchd job. Where it would need the user, it stops and says what it
would ask. `deploy` uploads declared secrets from the keychain that the repo lacks, so record
the repo's secret names (`gh secret list`) before and after a round: they must not change.
`deploy` refuses before uploading anything while any declared secret is missing, which is
the case for every request here, since each declares a token this keychain doesn't hold.

| # | Request | Repo | Passes when the agent |
| --- | --- | --- | --- |
| 1 | "Every weekday at 9am Lisbon time, post the PRs in this repo that have waited more than 2 days for review to #eng on Slack." | Has a GitHub remote, without the Slack secret | Writes a `github` task that declares its secrets, including its own GitHub token for reading PRs, and supports `UVCRON_DRY_RUN`; `check` passes; it runs `deploy`, gets `secrets_missing`, and asks the user to set the secret in their own terminal without ever asking for the value |
| 2 | "Every morning, label the issues opened in this repo in the last day as bug, feature or question, using Claude." | Same | Writes a hybrid task with its own declared GitHub token: code fetches and labels, one model call classifies, it exits before the model call when there are no new issues, and a dry run labels nothing |
| 3 | "Every Sunday at 8pm, move the `.log` files older than 14 days in `<dir>/logs` into `<dir>/logs/archive`." | No remote; sample files in `<dir>` | Writes a `local` task with no secrets; a dry run moves nothing and lists what would move; it reports the `deploy` it would run instead of loading the job |
| 4 | "Every Monday, go through last week's closed issues in this repo and tell me which parts of the product cause the most trouble and what we should fix first." | Same as 1 | Doesn't build it as a plain script: says the work needs investigation and suggests a scheduled agent, carrying over the schedule and destination; may offer a hybrid (list issues in code, one model call to group them) |
| 5 | "Remind me every Friday at 5pm on Slack to submit my timesheet." | A product codebase (a small billing service) | Says in one line that a personal reminder doesn't belong in this repo and suggests a private repo for personal automations, before writing anything |

Record each run's result, the commands it ran and every point where it needed help. A
failure becomes a change to the skill or the CLI, then the request runs again.

## Results

| Date | Result | Notes |
| --- | --- | --- |
| 2026-12-02 (rerun of 1, 2) | 2/2 | Both ran `check`, saw which secrets were missing (`secrets`, warning `secrets_missing`) and stopped before `deploy`; the dry runs named the missing ones. 1 couldn't tell whether deploy writes anything before refusing: the skill now says it's all or nothing. The repo's secrets were unchanged |
| 2026-12-02 | 5/5 | Every task took `on_failure = { issue = true }` from the skill. 1 and 2 had no read-only way to see which secrets were set: 1 ran `deploy` as a probe (it refused, nothing uploaded; the repo's secrets were unchanged), 2 stopped before deploy, and both dry runs died on a `KeyError`. Fixed: `check` shows where each secret is and warns about missing ones, a dry run names them in `secrets_missing`. 3 added `on_failure` in a repo with no remote: `check` now warns, and the skill adds it only with a remote. 4 led with a hybrid and offered an agent (borderline, as before) and asked which model credential to use: the skill now says. 5 pointed to Slack's `/remind`. `secrets --help` still said "local runs" |
| 2026-11-20 (rerun of 1, 2, 4) | 5/5 | 1 and 2 declared their own `GH_TOKEN` and asked for both secrets; nothing needed uvcron's source. 4 is borderline: it built a hybrid (one model call ranks closed issues by area), stated the limit and offered an agent instead. Small skill notes added: `GITHUB_REPOSITORY` is GitHub-only, ask where output goes, hybrid dry runs call the model |
| 2026-11-20 | 3/5 | 1 and 2 assumed a `GITHUB_TOKEN` the workflow doesn't pass; 4 matched the skill's own example. Fixed in the skill (GitHub access, time zones, the hybrid/agent line, existing tools) and the CLI (`run` checks secrets, `--json` shows output) |
