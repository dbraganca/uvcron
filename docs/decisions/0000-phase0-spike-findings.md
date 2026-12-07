# 0000: Phase 0 spike findings

Date: 2026-11-16. Status: accepted. This is the record behind ADR 0002 and the Phase 1 order.

## What was done

One real hybrid task was ported to uvcron. The task collects a week of PRs from GitHub and
tasks from Notion (code), asks `claude -p` once for a report (model), and posts it to Slack
(code). It used to be three scripts, a shell wrapper and a launchd job. It became one PEP 723
file with `[tool.uvcron]`, run locally by launchd through `uvcron run`, and on GitHub Actions
from a hand-written per-task workflow in a private home repo.

## Measured

| Run | Result | Duration |
| --- | --- | --- |
| Local, manual, `uvcron run` | ok | 253 s |
| Local, launchd schedule, `uvcron run` | ok | 124 s |
| GitHub, cron schedule | failed: two secrets not set yet | 33 s |
| GitHub, `workflow_dispatch` | ok, same report as local | 81 s (task 62 s, setup ~17 s) |

- The GitHub cron run started almost 9 minutes late; launchd fired on time.
- Setup: creating the repo and pushing took under a minute, and two secrets piped from the
  keychain took under a minute. A fine-grained PAT (~5 min, with instructions) and an API key
  were manual, and the first successful run waited 4 days on them.

## Findings

1. **Scripts break because the world changes.** The old job broke twice in one week because a
   dependency repo moved and was then archived, not because of a logic bug. The first manual
   fix was never re-run and was incomplete. A self-fix flow must reproduce the failure and
   re-run the task before reporting success, and may propose deleting code.
2. **Turning on a schedule before its secrets exist fails badly.** Pushing the workflow armed
   the cron, and the run failed with a third-party CLI hint and a traceback. `deploy` must refuse
   to enable a schedule until the task's secrets are set, and the runner should check declared
   secrets before starting.
3. **The failure record must point at the backend that ran.** The task's own failure message
   pointed at a local log that does not exist on Actions. That argues for `on_failure` in the
   runner, not in each task.
4. **Interactive `gh secret set` fails silently without a TTY.** Agents must never be told to
   run it. Piping (`… | gh secret set NAME`) works.
5. **A task ended up scheduled on two backends.** Moving a task needs one switch, or `status`
   must flag it.
6. **Secret names can't always be discovered.** Tasks that read secrets through a helper, not
   `os.environ[...]`, hide them from env discovery.
7. **Cron on GitHub is UTC.** A `timezone` key needs either two cron entries around DST or
   clear docs.
8. **A model step via `claude -p` adds node to the runner** (~7 s and a second runtime). Calling
   the API from the script avoids it.

## Run path

*Superseded (2026-12-02):* generated workflows keep running plain `uv run tasks/<task>.py`;
failure handling became two `gh` steps in the workflow, not a pinned `uvx uvcron` wrapper.
See design notes 03 and 04. The original decision follows.

The spike workflow calls `uv run tasks/<task>.py` because uvcron is not installable on the
runner yet. Decision: keep design note 03. Task files stay pure (no uvcron import, plain
`uv run` always works). Every scheduler calls one pinned wrapper (`uvx uvcron==X.Y.Z run <task>`
on Actions), so timeouts, secret checks, masking, failure records and `on_failure` behave the
same everywhere. Generated workflows stay readable and include an
`# equivalent to: uv run tasks/<task>.py` line. Findings 2 and 3 are both fixed by the wrapper.
