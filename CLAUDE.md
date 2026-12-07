# uvcron

uvcron lets a coding agent turn a recurring job into a plain Python script (PEP 723,
run with `uv`) that runs on a schedule with no LLM in the loop, and calls an agent back
only when the script breaks.

Positioning: agent platforms schedule prompts; uvcron schedules the code the agent wrote.

## Source of truth

- `docs/PLAN.md` is the project plan. Read it before any design decision.
- `docs/design/` holds one detailed note per topic (task types, developer experience,
  backends, failure handling, secrets and OAuth, repository layout, architecture and
  codebase). Read only the note the current checklist item needs.
- Current phase: **Phase 0 (Spike)**. Do not build Phase 1+ features unless asked.
- When a checklist item in the plan is done, tick it in `docs/PLAN.md` in the same PR.
- If an implementation choice contradicts the plan, stop and ask instead of deciding silently.

## Non-goals (push back if a task drifts here)

- No custom runtime or hosted runner.
- No SaaS connectors or SDK wrappers (Slack, Notion, Gmail). Tasks use normal libraries.
- No DAGs, fan-out or cross-task retries.
- No MCP server or web dashboard before Phase 3.
- Backends at launch: `local` (proof of concept and testing) and `github` (production) only.

## Stack

- Python 3.11+, `src/` layout: `src/uvcron/`.
- Project and env management with `uv`. CLI with Typer, terminal output with Rich.
- Tests with pytest; lint and format with ruff.

Common commands:

```
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run uvcron --help
```

## Design rules

- **Task files are the source of truth for what should run; backends are the source of
  truth for what did run.** The registry is derived on demand. No state file.
- **Every backend method is idempotent** (`deploy`, `remove`, `list_runs`,
  `get_logs`, `trigger`, `health`). Running `deploy` twice must be safe.
- **Generated files are readable and committed.** A workflow uvcron writes must make sense
  to someone who has never heard of uvcron.
- GitHub workflows are named `.github/workflows/uvcron-<task>.yml`. That name links a task
  to its runs. Pin action versions.

## CLI rules (agents are the primary users)

- Every command supports `--json` with compact, structured output and run links.
- Errors carry a stable code and the action that fixes it, e.g.
  `{"error": "workflow_not_on_default_branch", "fix": "merge PR #41"}`.
- Never prompt for input when stdin is not a TTY; fail with an error code instead.
- Exit codes: 0 success, 1 task/run failure, 2 usage or configuration error.

## Secrets rules (never break these)

- Never print, log or return a secret value, in any output mode, including errors and
  tracebacks. Commands report secret names and statuses only.
- The local runner masks known secret values in run logs and failure records.
- Never commit `.env` or anything under `~/.uvcron/`.

## Testing

- Unit tests make no network calls. Wrap `gh` and the GitHub API behind an interface and
  use a fake in tests.
- Tests that touch real GitHub or the real scheduler are marked `@pytest.mark.integration`
  and skipped by default.
- Every CLI command gets at least one test of its `--json` output shape.

## Working style

- For anything beyond a small fix, write a short plan first and wait for approval.
- One checklist item per PR where practical. Keep PRs small and reviewable.
- Prefer deleting code to adding options.
