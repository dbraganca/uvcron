# Backends

Both launch backends implement the same interface (`Backend` in `src/uvcron/backends/base.py`). Every method must be idempotent, so an agent can safely run `deploy` twice. The code has the methods a command uses so far (`deploy`, `deploy_state`, `list_runs`, `run_log`, `trigger`, `next_run`, `runs_url`, and `scheduled` for orphan detection); the others are added with the command that needs them.

| Method | Purpose |
| --- | --- |
| `deploy(task)` | Create or update the schedule for one task |
| `remove(task)` | Delete the schedule and generated files |
| `list_runs(task, limit)` | Recent runs: status, start, duration, link |
| `get_logs(run_id)` | Full or failed-step logs for one run |
| `trigger(task, dry_run)` | Run now, out of schedule: `gh workflow run` on the default branch, or `launchctl kickstart`. With `dry_run` (GitHub only), the workflow's `dry_run` input prefixes the run line with `UVCRON_DRY_RUN=1`, titles the run "(dry run)" so `status` skips it, and keeps the failure-issue steps out; a local task's dry run is `uvcron run --dry-run`, already on its target |
| `health()` | Is the schedule active, are credentials valid, is the deployed version current |

## Local: the proof-of-concept backend

Local plays the same role as Claude Code Desktop tasks or local Codex automations: zero setup, runs on your own machine, honest about the machine being asleep. It is the default for `uvcron test` and the first deploy target in the tutorial.

- **Scheduler.** macOS uses a launchd agent in `~/Library/LaunchAgents/uvcron.<repo dir>.<task>.plist`, loaded with `launchctl bootstrap` and reloaded when it changes; Linux will use a systemd user timer, with crontab as a fallback. Windows is out of scope for v1.
- **Schedule.** The cron expression becomes `StartCalendarInterval` entries (one per combination of restricted fields; a day of month and a day of week both set become two sets, as cron ORs them). launchd has no time zone setting, so `deploy` refuses a task `timezone` whose offsets differ from the Mac's (`timezone_not_local`).
- **Deploy.** Same contract as GitHub: `created`, `updated` or `unchanged`, never overwrites a file it didn't generate. It refuses when another checkout's job already uses the label (`label_taken`).
- **Missed runs.** A launchd calendar job fires once on wake if a run was missed while asleep. A systemd timer with `Persistent=true` does the same. Plain cron skips missed runs, so `status` labels cron-backed tasks accordingly.
- **Runner.** The scheduler calls `uvcron run <task>`, not the script directly. The wrapper loads secrets, runs `uv run tasks/<task>.py`, enforces a timeout, and appends one JSON line per run to `~/.uvcron/runs/<task>.jsonl` with the log file beside it.
- **Secrets.** `uvcron run` takes each declared secret from the environment, or else the macOS login keychain (service `uvcron`, account = the secret's name), and masks the values in the log. `uvcron secrets set NAME` stores one with hidden input. `deploy` refuses with `secrets_missing` until the keychain has every declared secret, since launchd jobs don't see shell variables. Nothing is copied anywhere.
- **Positioning.** Documented as "good for testing and always-on machines", never as a production target for a laptop.

## GitHub Actions: the production backend

- **One workflow per task**, named `.github/workflows/uvcron-<task>.yml`, with `schedule` and `workflow_dispatch` triggers. The name is the link between the task and its runs.
- **Steps:** checkout, `astral-sh/setup-uv` pinned to a version, the task's `setup` lines if any ([ADR 0004](../decisions/0004-setup-steps.md)), then the task. That step is plain `uv run tasks/<task>.py` (with `UVCRON_DRY_RUN=1` in front for a dry run), and stays so: the runner needs nothing from uvcron, and failure handling is two readable `gh` steps after it ([04-failure-handling.md](04-failure-handling.md)).
- **Safety defaults:** `timeout-minutes`, a `concurrency` group per task so runs never overlap, and least-privilege `permissions`.
- **Secrets:** the task header's `[tool.uvcron.secrets]` table is the list ([ADR 0003](../decisions/0003-declared-secrets.md)). Each is mapped into the run step's `env` under the same name. `deploy` lists the repo's secret names with `gh secret list` and uploads each missing one from the local keychain with `gh secret set`, the value on stdin and never on a command line; the result lists the names in `secrets_uploaded`. It never replaces a secret the repo already has, since a repo copy can differ on purpose (a token scoped for CI). If the keychain lacks any, it refuses with `secrets_missing` before uploading or writing anything, and the fix names the `uvcron secrets set NAME` commands for a human to run. Values pass through uvcron but never through the agent.
- **Deploy:** writes the workflow file and reports `created`, `updated` or `unchanged`. It refuses to overwrite a file it didn't generate (`file_not_generated`). It doesn't commit or push: until the same file is on the default branch it reports `workflow_not_on_default_branch` with the merge as the fix.
- **Drift:** `status` renders the workflow from the current task and compares it with the one on the default branch; it says `changed` when they differ. The same goes for the local plist. Only what deploy writes counts (schedule, time zone, secrets, setup, timeout). Code-only edits don't, because GitHub runs the task file from the same commit and launchd runs the working copy.
- **Known platform behaviour:** scheduled runs can be delayed under load, and scheduled workflows in public repos are disabled after 60 days without repo activity. `health()` detects a disabled workflow and `uvcron doctor` re-enables it.

## Later candidates

| Backend | Add when | Owner |
| --- | --- | --- |
| Modal | Users hit GitHub's limits: delays, heavy dependencies, GPUs, long runs | Core team, Phase 3 |
| AWS Lambda | An AWS-native contributor wants it | Community adapter |
| Cloud Run Jobs | A GCP-native contributor wants it | Community adapter |
