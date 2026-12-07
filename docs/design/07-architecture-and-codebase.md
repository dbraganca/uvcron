# Architecture and codebase

## Registry

No state file and no cache. `status` reads `tasks/*.py`, then asks each task's backend for its runs and deploy state, one thread per task, so it takes about as long as the slowest task (around 2 seconds on GitHub). A cache can come later if that stops being true. Next-run times are computed from the cron expression, from the workflow's UTC lines for GitHub, and labelled approximate there. Drift is a task whose deploy would now write a different workflow or plist (`changed`, found by rendering and comparing) or a schedule with no task behind it (`orphan_schedule`: a deleted or renamed task, or one moved to another target), which `status` lists with the command that removes it. `TASKS.md` is regenerated on each deploy: one row per task with what it does, schedule, target and a link to its runs.

## Agent interface

The CLI is the only interface at launch, because coding agents already have a shell.

- Every command takes `--json` and returns compact, structured results with run links.
- Errors carry a code and the command that fixes it, such as `{"error": "workflow_not_on_default_branch", "fix": "merge PR #41"}`.
- No command waits for input when it isn't attached to a terminal.
- `uvcron init` installs a short skill that teaches the commands, the task types and the placement rule. It is one file, `.agents/skills/uvcron/SKILL.md`, where Codex, Cursor and Copilot look, plus a `.claude/skills/uvcron` symlink for Claude Code, which reads only that folder. No `AGENTS.md` section: every major agent loads skills now, and a skill costs no context until a request needs it.
- An MCP server is a Phase 3 option for clients without a shell.

## uvcron's own repository

```
uvcron/
├── pyproject.toml            # console script: uvcron = uvcron.cli:app
├── README.md
├── CLAUDE.md
├── CHANGELOG.md
├── LICENSE
├── docs/
│   ├── PLAN.md
│   ├── smoke-test.md         # 5 agent requests run before each release
│   ├── design/               # these design notes, one file each
│   └── decisions/            # short ADRs, e.g. 0001-task-metadata-format.md
├── src/uvcron/
│   ├── __init__.py           # version only: no API for task scripts
│   ├── __main__.py
│   ├── cli/                  # Typer app, one module per command group
│   │   ├── tasks.py          # new, check, test, deploy, remove, run
│   │   ├── status.py         # status, logs, doctor
│   │   ├── secrets.py        # request, set, status, rotate
│   │   └── output.py         # --json vs Rich rendering, error envelope
│   ├── errors.py             # stable catalogue of error codes and fixes
│   ├── task.py               # parse PEP 723 + [tool.uvcron], validate
│   ├── schedule.py           # cron, timezone-to-UTC expansion, next run
│   ├── runner.py             # uvcron run: timeout, run log, masking, token refresh
│   ├── registry.py           # derived status, cache, drift detection
│   ├── failure/              # notify, issue and agent handlers
│   ├── secrets/              # store.py, form/, oauth.py
│   ├── backends/
│   │   ├── base.py           # Backend protocol
│   │   ├── local/            # launchd.py, systemd.py, crontab.py
│   │   └── github/           # workflow.py (render), gh.py (CLI wrapper), backend.py
│   ├── templates/            # workflow, launchd plist, systemd units, TASKS.md, skill
│   └── presets/oauth/        # google.toml, microsoft.toml, hubspot.toml (data only)
├── examples/tasks/           # stale_prs.py (plain), label_issues.py (hybrid), archive_logs.py (local)
├── tests/
│   ├── unit/
│   ├── fakes/                # FakeGitHub, FakeScheduler, FakeKeyring
│   ├── golden/               # expected generated workflows and plists
│   └── integration/          # marked; real gh, launchd, systemd
└── .github/workflows/
    ├── ci.yml                # ruff + pytest on macOS and Linux
    └── release.yml           # PyPI trusted publishing on tag
```

**Choices worth keeping**

- **No task-facing API.** `src/uvcron/__init__.py` exports nothing tasks need; OAuth tokens arrive as environment variables from the runner.
- **Golden tests for generated files.** Each template change shows up as a reviewable diff in `tests/golden/`.
- **Fakes over mocks.** Small fakes of GitHub, the scheduler and the keyring keep unit tests fast and `gh` out of them.
- **Decisions as ADRs** in `docs/decisions/`, so Claude Code and contributors see why, not just what.
- **Trusted publishing.** `release.yml` publishes through GitHub's OIDC integration, so no PyPI token is stored.
- **Examples, not dogfood.** Real dogfood tasks live in your home automations repo, as a user would set them up.

Phase 0 needs only `cli/tasks.py` (for `run`), `task.py`, `runner.py`, one example task and the test scaffold.
