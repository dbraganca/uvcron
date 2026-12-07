# 0004: Optional setup lines for tools a task shells out to

Date: 2026-11-17. Status: accepted.

## Context

Some tasks call a command-line tool that `uv` can't install, most often `claude -p` for the
one model step in a hybrid task. The generated workflow had no way to install it, so the
choice was to port every such task to the Anthropic SDK or to hand-edit the workflow.

Porting changes behaviour: `claude -p` brings Claude Code's own system prompt and defaults,
and it also runs locally on the user's Claude login with no API key. Many uvcron users are
Claude Code users with exactly that setup, so `claude -p` is a reasonable thing for a task
to call.

## Decision

- `[tool.uvcron]` takes an optional `setup` list of shell commands, e.g.
  `setup = ["npm install -g @anthropic-ai/claude-code@2.1.326"]`.
- The GitHub workflow runs each line as its own step after `setup-uv` and before the task.
  The local runner does not run them: the tool is expected to be installed on the machine.
- `uvcron check` warns `setup_unpinned` when an npm, pnpm, yarn, pip or `uv tool` install
  line names a package without a version, because an unpinned CLI can change a task's
  output from week to week.

## Consequences

- The plan's line that a task "runs with plain `uv run` anywhere" now holds for tasks
  without `setup`. Tasks with `setup` also need those tools installed.
- `setup` is general-purpose, not specific to Claude. It is not a place for secrets: lines
  are written into the committed workflow as they are.

## Revisit if

- Tasks start using `setup` for things that belong in the task's dependencies.
- A task needs setup that differs between local and GitHub.
