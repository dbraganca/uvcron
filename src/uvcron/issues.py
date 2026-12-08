"""on_failure = { issue = true }: one open GitHub issue per failing task.

A failed or timed-out run opens the issue, or comments on the one already open; the next
successful run closes it. The text carries the status and where to find the log, never the
task's output, so no secret value can reach an issue. The GitHub workflow does the same
with `gh` in shell steps (see backends/github/workflow.py); this is the local runner's half.
"""

from __future__ import annotations

from uvcron.backends.github.gh import GitHub
from uvcron.errors import UvcronError
from uvcron.runner import RunRecord, read_runs
from uvcron.task import Task

_LOOKBACK = 50  # local runs searched for the last successful one


def title(task_name: str) -> str:
    return f"uvcron: {task_name} is failing"


def body(task_name: str) -> str:
    return (
        f"The scheduled task `tasks/{task_name}.py` failed. uvcron comments here on each "
        "further failure and closes this issue when a run succeeds.\n\n"
        f"Logs: `uvcron logs {task_name} --failed`. To have an agent fix it, assign this "
        "issue to one or mention it."
    )


NO_GOOD_RUN = "No successful run yet."
SAME_CODE = (
    "No code changes since the last successful run: the cause is likely outside the code "
    "(a token, a permission, an API, the data)."
)


def changes(repo: str, good: str | None, now: str | None) -> str:
    """What changed between the last successful run's commit and this run's; empty when
    this run's commit is unknown."""
    if not good:
        return NO_GOOD_RUN
    if not now:
        return ""
    if good == now:
        return SAME_CODE
    return (
        f"Changes since the last successful run: https://github.com/{repo}/compare/{good}...{now}"
    )


def after_local_run(task: Task, record: RunRecord, gh: GitHub) -> str | None:
    """report() for a run that just ended here. The run is recorded either way, so a GitHub
    error comes back as what happened to the issue rather than raised."""
    previous = read_runs(task.name, _LOOKBACK)[1:]
    good = next((r.get("commit") for r in previous if r["status"] == "ok"), None)
    where = f"log: `uvcron logs {task.name}` on the machine that ran it"
    try:
        return report(gh, task.name, record.status, where, good, record.commit)
    except UvcronError as e:
        return f"not updated ({e.code}): {e.fix}"


def report(
    gh: GitHub, task_name: str, status: str, where: str, good: str | None, now: str | None
) -> str | None:
    """Open, comment on or close the task's issue. Returns what it did, or None.

    `good` and `now` are the commits of the last successful run and of this one."""
    number = gh.open_issue(title(task_name))
    if status == "ok":
        if number is None:
            return None
        gh.close_issue(number, f"Recovered: a run succeeded. {where}")
        return f"closed #{number}"
    what = changes(gh.repo().name, good, now)
    if number is None:
        text = _paragraphs(body(task_name), f"{status}: {where}", what)
        number = gh.create_issue(title(task_name), text)
        return f"opened #{number}"
    gh.comment_issue(number, _paragraphs(f"{status} again: {where}", what))
    return f"commented on #{number}"


def _paragraphs(*texts: str) -> str:
    return "\n\n".join(t for t in texts if t)
