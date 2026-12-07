# 0002: One GitHub workflow per task, not a dispatcher

Date: 2026-11-16. Status: accepted.

## Context

The GitHub backend can schedule tasks in two ways:

- **Per task:** one `.github/workflows/uvcron-<task>.yml` per task, with that task's cron.
- **Dispatcher:** one workflow that wakes every 5 minutes, works out which tasks are due, and
  runs them.

The Phase 0 spike ran a real task with a hand-written per-task workflow
([ADR 0000](0000-phase0-spike-findings.md)).

## Decision

One workflow per task.

## Reasons

- **The file name links a task to its runs.** `list_runs`, `get_logs`, `status` and drift
  detection filter by workflow, and the Actions UI already groups runs that way.
- **A generated file explains itself.** It says when the task runs and how, with no uvcron
  logic needed to read it (goal 4 in the plan).
- **GitHub schedules are late.** The spike's cron run started almost 9 minutes after its
  time. A dispatcher that wakes every 5 minutes cannot keep time on top of that, and it
  would have to track which ticks it missed.
- **Cost and noise.** A dispatcher uses runner minutes around the clock and fills one run
  history with every task's runs and empty ticks.

## Consequences

- Repos with many tasks get many workflow files. That's acceptable for now; we can revisit
  it if a dogfood repo passes about 20 tasks.
- Workflows need no shared state. Each one is created and removed independently, which
  keeps `deploy` and `remove` idempotent.
