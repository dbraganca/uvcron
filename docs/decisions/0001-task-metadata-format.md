# 0001: Task metadata format

Status: accepted (2026-11-10)

## Context

uvcron needs per-task settings (schedule, timezone, target, failure handling, timeout) that
travel with the job. A task must stay a plain Python script: it imports nothing from uvcron
and runs with `uv run` anywhere, with or without uvcron installed.

## Decision

Settings live in a `[tool.uvcron]` table inside the task file's PEP 723 header, next to
`dependencies`:

```python
# /// script
# dependencies = ["httpx"]
#
# [tool.uvcron]
# schedule = "0 9 * * 1-5"
# timezone = "Europe/Lisbon"
# target = "github"
# timeout = 30
# ///
```

PEP 723 reserves `tool.*` tables for tool-specific metadata, so `uv run` ignores ours.

Keys in Phase 0: `schedule` (5-field cron), `timezone`, `target` (`local` | `github`),
`on_failure` (table), `timeout` (minutes, default 30). Unknown keys are errors with a
"did you mean" fix, so a typo like `shedule` never silently disables a schedule.

## Consequences

- One self-contained file per job; copying it elsewhere carries its schedule and dependencies.
- Changing a schedule is a normal code change, reviewed in a PR.
- Validation (`uvcron check`) parses the header with `tomllib`; no extra config file to drift.
- The header is TOML inside comments, which is slightly awkward to hand-edit.

## Alternatives rejected

- **Sidecar file** (`tasks.toml` or YAML): separates schedule from code and can drift from it.
- **Decorator or in-code API**: forces an import from uvcron, so the script no longer runs
  standalone.
- **Comment directives** (`# uvcron: schedule=...`): ad hoc syntax with no standard parser.
