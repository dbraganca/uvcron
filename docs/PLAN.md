# uvcron: Project Plan

2026-11-10

uvcron lets a coding agent turn a recurring job into a plain Python script that runs on a schedule with no LLM in the loop, and calls an agent back only when the script breaks. *Agent platforms schedule prompts; uvcron schedules the code the agent wrote.*

This page is what to build and in what order. Detailed designs are in [design/](design/); read a note when its checklist item comes up.

## Scope

The target user already uses Claude Code, Cursor or Codex, has a GitHub repo, and wants recurring jobs without paying a model to run them.

**Goals for v1.0**

1. An agent goes from "do X every Friday at 5pm" to a tested, deployed GitHub Actions job in one conversation.
2. One command, readable by humans and by agents with `--json`, shows every task, where it runs, its last result and its next run.
3. A failed run reaches the human and, optionally, an agent, with the traceback attached.
4. Everything uvcron generates is readable and editable without uvcron installed.

**Non-goals:** a custom runtime or hosted runner; SaaS connectors or SDK wrappers; DAGs or cross-task orchestration; sub-minute schedules; an MCP server or web dashboard before the CLI is proven with agents.

## Task types

| Type | What runs each time | Use when |
| --- | --- | --- |
| Plain script | Code only | The logic is fixed |
| Hybrid script | Code, with model calls at specific steps | Most of the run is mechanical; one step needs judgment |
| Routine (agent platform, not uvcron) | A full agent session | The whole run is open-ended reasoning |

The Sentry triage example and the rules for hybrid tasks are in [01-task-types.md](design/01-task-types.md).

## Task format

One self-contained file per job in `tasks/`. Dependencies, schedule, failure handling and secret descriptions live in the PEP 723 header, with uvcron's settings in `[tool.uvcron]`:

```python
# /// script
# dependencies = ["httpx"]
#
# [tool.uvcron]
# schedule = "0 9 * * 1-5"
# timezone = "Europe/Lisbon"
# target = "github"
# on_failure = { issue = true }
# ///
import httpx

def main():
    ...

if __name__ == "__main__":
    main()
```

The script imports nothing from uvcron and runs with plain `uv run` anywhere. A task that shells out to a tool `uv` can't install lists it in an optional `setup` key ([ADR 0004](decisions/0004-setup-steps.md)). `uvcron check` validates the header before every `test` and `deploy`.

## Architecture

```
Coding agent ──writes──► tasks/*.py ◄── Developer
     │                       │              │
CLI, agent mode (--json)     │      CLI, terminal mode
     └───────────► uvcron core: compiler · registry (derived) · runner
                         │                        │
                 Local backend              GitHub Actions backend
           (launchd / systemd timer)   (uvcron-<task>.yml, gh secrets)
```

- **Two sources of truth.** Task files say what should run; each backend says what did run. The registry joins them on demand, with no state file.
- **Two backends at launch.** Local (launchd or systemd) is the proof-of-concept and test backend; GitHub Actions, one workflow per task, is production. See [03-backends.md](design/03-backends.md).
- **CLI only.** Every command has `--json`, errors name their fix, and `init` installs a skill that teaches the agent. See [07-architecture-and-codebase.md](design/07-architecture-and-codebase.md).
- **Failures route outward.** `on_failure = { issue = true }` keeps one GitHub issue open per failing task; an agent assigned to it opens a fix PR. See [04-failure-handling.md](design/04-failure-handling.md).
- **Secrets never enter the chat.** A local form collects values, the OS keychain stores them, and deploy syncs only what each task reads. See [05-secrets-and-oauth.md](design/05-secrets-and-oauth.md).
- **Tasks share repos.** A private home repo by default; tasks about a codebase live in that codebase. See [06-repository-layout.md](design/06-repository-layout.md).

## Roadmap

Each phase opens only when the previous gate is met.

| Phase | Length (estimate) | Gate to leave it |
| --- | --- | --- |
| 0: Spike | about 2 weeks | One real task running on GitHub |
| 1: MVP | about 6 weeks | 5 dogfood tasks healthy for 4 weeks |
| 2: Agents | about 4 weeks | 5 of 5 smoke-test requests pass |
| 3: Grow | after launch | — |

**Phase 0: Spike.** Validate the task format with the least code, on a task you already rely on.

- [x] Decide task metadata format: `[tool.uvcron]` in the PEP 723 header
- [x] Port the simplest existing task with a hand-written workflow, and record the baseline: setup time, manual steps, rough edges
- [x] Local runner writes a JSONL run log
- [x] Settle one workflow per task vs a dispatcher (Open questions)

**Phase 1: MVP.** Turn the spike into the tool, with both launch backends behind one interface.

- [x] Header parsing and validation: schedule, timezone, target, declared secrets, with env var discovery as a warning ([ADR 0003](decisions/0003-declared-secrets.md))
- [x] Local backend: launchd deploy and the `uvcron run` wrapper
- [x] GitHub backend: workflow generation, `deploy` with secret upload, `list_runs` and `get_logs`
- [x] CLI: `init`, `check`, `run`, `deploy`, `trigger`, `status`, `logs`, `secrets set`
- [x] Derived registry (parallel lookups instead of a cache), drift detection, TASKS.md
- [x] Start the 4-week dogfood period (from 2026-11-16; five tasks from 2026-11-24, six from 2026-12-01)

**Phase 2: Agents.** Make the agent the primary user and launch publicly.

- [x] Agent-ready CLI (`--json` everywhere, errors that name the fix, no prompts outside a terminal) and the skill, including task types and the placement rule
- [x] `on_failure = { issue = true }`: one GitHub issue per failing task, closed on recovery; agents are called back through the issue ([04-failure-handling.md](design/04-failure-handling.md))
- [x] Secrets: the macOS keychain, `uvcron secrets set`, and upload of missing GitHub secrets on deploy
- [x] Release smoke test in `docs/smoke-test.md` (5/5 on 2026-12-02)
- [ ] README led by the prompt-vs-script contrast (done); publish and announce

**Phase 3: Grow, only on demand.** Moved here from Phases 1 and 2 on 2026-12-02 because dogfooding never needed them: systemd timers, `health`, `doctor`, `new`, `test`, a secrets form and OAuth presets (Google, Microsoft, HubSpot), and the Slack, Claude routine and Cursor failure handlers. Also: Modal; Lambda and Cloud Run as community adapters; `uvcron move`, `status --all` and team ownership; rotating OAuth tokens; an MCP server for clients without a shell; a local dashboard.

## Validation

- **Dogfooding.** Before public release, run at least five real jobs for four weeks, starting with the existing tasks that motivated the project plus one or two that didn't. Every manual fix becomes an issue.
- **Smoke test.** Before each release, five requests run by hand in Claude Code: a plain script, a hybrid task, one that should stay a routine, a missing secret, and the default-branch error. Each passes if it ends correctly without manual help.
- **Targets.** The three gates above, plus under 10 minutes from request to first successful deploy.
- **Kill or pivot.** If agents still need manual help on most smoke-test requests after two rounds of fixes, fall back to a skill plus a small CLI for status and secrets. If a major platform ships script compilation for routines, position uvcron as the open, multi-backend version.

## Risks

| Risk | Likelihood | Mitigation |
| --- | --- | --- |
| Agent platforms add "compile routine to script" | Medium | Stay open, multi-backend and readable |
| GitHub schedule delays or silent disabling erode trust | High | `health()` checks, `doctor`, "approximate" next-run labels |
| Secrets leak through logs or failure records | Low | Redaction by secret name; generated workflows never echo env |
| Scope creep and maintainer time | High | Non-goals; Phase 3 only on demand; every feature tied to a dogfood issue |

## Open questions

- [ ] Where do tasks keep state between runs: a file committed by the job, an Actions cache, an external store, or the source system itself, as the hybrid example favours?

**Decided:** the name uvcron (registered on PyPI); the MIT licence; task metadata in `[tool.uvcron]`; CLI first, MCP later; a release smoke test instead of an eval suite; one workflow per task, not a dispatcher ([ADR 0002](decisions/0002-one-workflow-per-task.md)); declared secrets are the source of truth, not code scanning ([ADR 0003](decisions/0003-declared-secrets.md)).
