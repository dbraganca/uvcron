# Task types and hybrid tasks

Every job is one of three types. The agent chooses by asking how much of each run needs reasoning, not whether any of it does.

| Type | What runs each time | Use when | Example |
| --- | --- | --- | --- |
| Plain script | Code only | The logic is fixed | Post PRs open more than 2 days to Slack |
| Hybrid script | Code, with model calls at specific steps | Most of the run is mechanical; one step needs judgment | Sentry triage and fix, below |
| Routine (agent platform, not uvcron) | A full agent session | The whole run is open-ended reasoning | Review this week's PRs and write a summary |

Hybrid scripts are likely uvcron's strongest use case: the savings over a routine are largest there, and they stay within the no-connectors principle, since model calls use the normal Anthropic SDK or `claude -p`.

The two ways to make a model call:

- **Anthropic SDK:** a normal dependency, nothing to install on the runner, and the request is exactly what the code says. It needs an `ANTHROPIC_API_KEY` everywhere, including locally.
- **`claude -p`:** runs locally on the user's Claude login with no API key, and brings Claude Code's system prompt and defaults. On GitHub it needs a pinned install in `setup` ([ADR 0004](../decisions/0004-setup-steps.md)) and an API key secret.

## Worked example: Sentry triage and fix

```python
# /// script
# dependencies = ["httpx", "anthropic"]
#
# [tool.uvcron]
# schedule = "*/15 * * * *"
# target = "github"
# ///
issues = sentry.new_unresolved_issues(since=last_run)     # plain API call
issues = [i for i in issues if not already_attempted(i)]  # deterministic dedup
if not issues:
    exit(0)                                               # most runs end here, for free

for issue in issues:
    verdict = triage(issue)       # small model, structured output:
                                  # {"fixable": true, "confidence": 0.9, "reason": "..."}
    if verdict.fixable and verdict.confidence > 0.8:
        launch_fix_agent(issue)   # Claude Code headless in the runner, or a routine trigger
    mark_attempted(issue)         # a tag on the Sentry issue
```

Compared with running the same job as a routine:

- **Cost:** most runs find nothing new and exit in seconds with no tokens spent.
- **Frequency:** every 15 minutes, below the routine's one-hour minimum.
- **Determinism where it matters:** deduplication, daily caps and the confidence threshold are code, not instructions a model might ignore.
- **Right model per step:** a small model triages; the expensive agent runs only on issues that pass the filter.
- **Audit trail:** each run logs what it saw, what it decided and why.

## Rules for hybrid tasks

1. Exit before any model call when there is nothing to do.
2. Put guardrails in code: thresholds, daily caps, deduplication.
3. Keep state in the source system where possible, such as a tag on the issue, so nothing extra needs storing.
4. Isolate agent steps. A step that reads untrusted text (error messages, emails, tickets) and writes code runs in its own job with repo access only, draft-PR permission and no production secrets.
5. Under `UVCRON_DRY_RUN`, run the triage and log the decisions, but skip launching agents and marking issues.
