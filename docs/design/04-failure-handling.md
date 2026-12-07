# Failure handling

The cheap path runs every time; an agent is paid for only when something breaks. uvcron detects and reports failures; agent platforms do the fixing.

## Built: `on_failure = { issue = true }`

One GitHub issue per failing task, in the task's repo, titled `uvcron: <task> is failing`:

1. A failed or timed-out run opens the issue, or comments on it if one is already open. Failing every day for a week gives one issue with seven comments.
2. The next successful run closes it with a comment.
3. The text holds the status, where the log is (the run link on GitHub, the log path locally) and what changed since the last successful run: a compare link between its commit and this run's, "no code changes" (so the cause is likely a token, a permission, an API or the data), or "no successful run yet". Never the task's output, so neither secret values nor data from error messages can reach an issue. On GitHub the last good commit comes from `gh run list --status success`; locally each run record keeps its `commit`.

**Calling an agent back** goes through the issue. Assigning it to an agent, or mentioning one, uses whatever the user already has (Claude, Cursor, Codex); the agent reads `uvcron logs <task> --failed` and opens a fix PR, which a human reviews like any other. uvcron talks to no agent API.

**Where it runs:**

- **github:** two steps at the end of the generated workflow, in plain shell with `gh` and the workflow's own token (`permissions: issues: write`), so the file still makes sense to someone who has never heard of uvcron. `if: failure()` opens or comments; `if: success()` closes. The task's `timeout-minutes` sits on the run step, not the job, so a timeout still reaches the failure step.
- **local:** `uvcron run` does the same with the user's logged-in `gh` (`uvcron.issues`). If `gh` or the network fails, the run is still recorded, and the output says the issue wasn't updated and why. Dry runs and runs of `github` tasks on this Mac leave issues alone.

## Not built (Phase 3, on demand)

Other handlers stay out until dogfooding asks for them: a Slack webhook, a POST to a Claude Code routine or Cursor automation, a per-day rate limit and error signatures for agent handlers, and detecting failures only a human can fix, such as an OAuth `invalid_grant`. An issue already reaches a human and any agent, and the task itself can DM on failure when that matters.
