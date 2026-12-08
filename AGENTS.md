# uvcron

uvcron lets a coding agent turn a recurring job into a plain Python script (PEP 723,
run with `uv`) that runs on a schedule with no LLM in the loop, and calls an agent back
only when the script breaks.

Positioning: agent platforms schedule prompts; uvcron schedules the code the agent wrote.

`docs/decisions/` records why the main choices were made. If a change contradicts one,
raise it instead of deciding silently.

## Non-goals (push back if a change drifts here)

- No custom runtime or hosted runner.
- No SaaS connectors or SDK wrappers (Slack, Notion, Gmail). Tasks use normal libraries.
- No DAGs, fan-out or cross-task retries.
- No MCP server or web dashboard.
- Backends: `local` (launchd on macOS) and `github` (GitHub Actions) only.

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
- **Every backend method is idempotent.** Running `deploy` twice must be safe.
- **Generated files are readable and committed.** A workflow uvcron writes must make sense
  to someone who has never heard of uvcron.
- GitHub workflows are named `.github/workflows/uvcron-<task>.yml`. That name links a task
  to its runs. Pin action versions.
- `src/uvcron/SKILL.md` is what agents learn uvcron from. A change to behaviour updates it
  and the README in the same PR; a change to the skill reruns `docs/smoke-test.md`.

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

- Unit tests make no network calls. `gh` and the GitHub API sit behind an interface with a
  fake in tests.
- Tests that touch real GitHub or the real scheduler are marked `@pytest.mark.integration`
  and skipped by default.
- Every CLI command gets at least one test of its `--json` output shape.

## Working style

- Keep PRs small and reviewable, one change each.
- Prefer deleting code to adding options.
