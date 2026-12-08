# uvcron

uvcron lets a coding agent turn a recurring job into a plain Python script (PEP 723, run with
[`uv`](https://docs.astral.sh/uv/)) that runs on a schedule with no LLM in the loop, and calls an
agent back only when the script breaks.

*Agent platforms schedule prompts; uvcron schedules the code the agent wrote.*

## Why a script, not a scheduled prompt

Most recurring jobs are the same steps every time: fetch something, filter it, post it. A
scheduled prompt makes a model rediscover those steps on every run. uvcron has your agent
work them out once, as code, and then runs the code.

| | Scheduled prompt | uvcron task |
| --- | --- | --- |
| Each run | A model session | `uv run tasks/<task>.py` |
| Cost per run | Tokens, every time | Nothing (or one model call, for the one step that needs judgment) |
| Same input, same output | Not guaranteed | Yes |
| What you review | A prompt | A diff |
| When it breaks | You may not notice | The run fails, an issue opens, an agent is called back |

Some jobs really do need a model at every run: reading code, investigating, deciding what to
look at. Those belong on an agent platform, and the skill tells your agent so. Many sit in
between: mechanical except for one step that classifies or summarizes. uvcron runs those as
*hybrid* tasks, code with a single model call that returns structured output.

## Real numbers

From dogfooding six tasks for three weeks:

- **A daily engineering digest**, DMed to nine engineers: their tracker tasks, assigned
  error-tracker issues and PRs. Plain code, 0 model calls, about 42 s per run on GitHub
  Actions. The same job as an agent prompt, measured once for a single engineer, cost $0.88
  and 47 s, and came back with two of its four sections missing (a connector couldn't run
  the query) and one list capped. At that rate, nine engineers every weekday is about
  $8 a run, roughly $170 a month, for a worse digest.
- **Email to calendar**, a hybrid on a Mac: one structured model call per email thread
  (20 to 55 a day) decides whether a meeting was agreed; code does the rest.
- Three of the six tasks never call a model at all.

## How it works

1. You ask your coding agent for a recurring job in plain words: "every weekday at 9, post
   the PRs waiting for review to #eng".
2. Using the uvcron skill, it writes `tasks/stale_prs.py`: a normal script whose PEP 723
   header says when and where it runs. It checks the header and tries a dry run.
3. `uvcron deploy` schedules it on **GitHub Actions** (a generated, readable workflow) or on
   **this Mac** (a launchd job). No server, no runtime, no SDK: the script imports nothing
   from uvcron.
4. If a run fails, uvcron opens one GitHub issue for the task. Assign it to an agent to get a
   fix PR. The next successful run closes it.

## Install

```bash
uv tool install uvcron
```

In the repo that will hold your tasks (a private repo is a good home for personal ones):

```bash
uvcron init     # installs the skill: .agents/skills/uvcron/SKILL.md, linked from .claude/skills
```

Commit what it writes. Agents that read skills (Claude Code, Codex, Cursor, Copilot) now know
how to write, test and deploy tasks. You need [`uv`](https://docs.astral.sh/uv/), and for
GitHub tasks the [GitHub CLI](https://cli.github.com), logged in. Local tasks need macOS.

## A task

More in [examples/tasks](https://github.com/dbraganca/uvcron/tree/main/examples/tasks): a plain GitHub task, a hybrid with one structured
model call, and a local file job.

```python
# tasks/stale_prs.py
# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx"]
#
# [tool.uvcron]
# schedule = "0 9 * * 1-5"
# timezone = "Europe/Lisbon"
# target = "github"
# timeout = 5
# on_failure = { issue = true }
#
# [tool.uvcron.secrets]
# GH_TOKEN = { help = "Fine-grained token, Pull requests: read", get = "https://github.com/settings/personal-access-tokens/new" }
# SLACK_TOKEN = { help = "Slack bot token with chat:write", pattern = "^xoxb-" }
# ///
"""Weekday digest of the PRs that have waited more than 2 days for review."""

import os

import httpx

DRY_RUN = bool(os.environ.get("UVCRON_DRY_RUN"))


def main():
    ...  # search PRs with GH_TOKEN; post to Slack unless DRY_RUN


if __name__ == "__main__":
    main()
```

Without uvcron it is still just `uv run tasks/stale_prs.py`.

## Commands

Run them from the repo root that contains `tasks/`. Every command takes `--json` for agents.

```bash
uvcron check [task]                     # validate headers; show where each declared secret is
uvcron run <task> --dry-run             # run here with UVCRON_DRY_RUN=1: read everything, write nothing
uvcron deploy <task>                    # schedule it on its target; safe to run twice
uvcron trigger <task> --dry-run --wait  # github: a dry run on GitHub itself, writes nothing
uvcron trigger <task> --wait            # run a deployed task now and wait for the result
uvcron status                           # every task: schedule, last run, deploy state
uvcron logs <task> --failed             # output of the latest failed run
uvcron secrets set <NAME>               # store a secret in the macOS keychain (asks, input hidden)
```

Exit codes: `0` success, `1` the task failed or timed out, `2` usage or configuration error.
Errors carry a stable code and the fix:

```json
{"error":"unknown_key","message":"Unknown key 'shedule' in [tool.uvcron].","fix":"did you mean 'schedule'?"}
```

### Targets

- **`github`**: `deploy` writes `.github/workflows/uvcron-<task>.yml` and `TASKS.md`. Commit
  them and merge into the default branch; GitHub only schedules workflows from there. Code-only
  edits need no redeploy.
- **`local`**: `deploy` writes and loads a launchd job that calls `uvcron run <task>`. It runs
  only while the Mac is on; a run missed asleep happens on wake, and on battery a run can
  stall across sleep, so make local tasks safe to run late or twice.

`uvcron run` keeps a JSON line per run in `~/.uvcron/runs/<task>.jsonl` and the output beside
it (set `UVCRON_HOME` to move it). `status` reads GitHub runs with `gh`, and also lists
schedules whose task was deleted or renamed.

### Secrets

Each task declares every secret it reads in `[tool.uvcron.secrets]`, and reads it from the
environment (`os.environ["NAME"]`). Values live in the macOS keychain, entered by a human with
`uvcron secrets set NAME`; agents only ever see names and statuses.

- Local runs read them from the keychain and mask their values in the log.
- `deploy` uploads to GitHub each declared secret the repo doesn't have yet, value on stdin,
  and never replaces one it already has. While any is missing, it refuses with
  `secrets_missing` and writes nothing.
- `uvcron check` shows where each one is (`keychain`, `github`, or missing), so an agent never
  needs `deploy` to find out.

### Failures

`on_failure = { issue = true }` keeps one open issue per failing task, titled
`uvcron: <task> is failing`. Each further failure adds a comment; the next successful run
closes it. On GitHub this is two plain steps in the workflow using its own token; locally,
`uvcron run` does it with your `gh`. The issue holds the status, a link to the log and what
changed since the last successful run (a compare link, or "no code changes" when the cause
is outside the code), never the task's output. Dry runs leave it alone.

## `[tool.uvcron]` keys

| Key | Meaning |
| --- | --- |
| `schedule` | 5-field cron expression in numbers, as GitHub Actions accepts |
| `timezone` | IANA name. GitHub cron is UTC, so the workflow uses the zone's standard time: during daylight saving a 9:00 task runs at 10:00. For `local`, it must match the Mac's |
| `target` | `github` or `local` |
| `timeout` | minutes before the run is killed (default 30) |
| `on_failure` | `{ issue = true }`, see [Failures](#failures) |
| `secrets` | the secrets the task reads, one per line: `NAME = { help = "...", get = "https://...", pattern = "^..." }`, all fields optional |
| `setup` | shell commands the GitHub workflow runs before the task, e.g. `["npm install -g some-cli@1.2.3"]`; pin versions |

## Status

Version 0.1. Backends: GitHub Actions and launchd on macOS. Not yet: Linux or Windows local
runs, other failure handlers (Slack, agent webhooks), OAuth helpers. The plan is in
[docs/PLAN.md](https://github.com/dbraganca/uvcron/blob/main/docs/PLAN.md) and the design notes in [docs/design/](https://github.com/dbraganca/uvcron/tree/main/docs/design).

## Development

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

MIT licence.
