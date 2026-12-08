"""The registry: what should run (task files) joined with what does (each backend).

Derived on every call, with no state file or cache: tasks are looked up in parallel, so
`status` takes about as long as its slowest task. Drift shows up two ways: a task edited
since its deploy (`changed`), and a schedule left behind by a task that was deleted,
renamed or moved to another target (an `orphan_schedule` row).
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from uvcron import keychain, tasks_md
from uvcron.backends.base import PENDING, Backend, DeployResult, Run, write_generated
from uvcron.backends.github.gh import GitHub
from uvcron.errors import UvcronError
from uvcron.task import CheckResult, Task, check_task, load_task

FAILED = ("failed", "timeout")
POLL_SECONDS = 5.0


@dataclass(frozen=True)
class TaskStatus:
    task: str
    target: str
    schedule: str | None
    timezone: str | None
    deployed: str  # deployed | changed | not_deployed
    last_run: Run | None
    next_run: str | None  # ISO time in UTC; None when not deployed or no schedule

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        if self.last_run:
            d["last_run"] = self.last_run.to_dict()
        return d


def task_status(task: Task, backend: Backend, now: datetime | None = None) -> TaskStatus:
    runs = [r for r in backend.list_runs(task, limit=10) if not r.dry_run][:1]
    deployed = backend.deploy_state(task)
    upcoming = None
    if deployed != "not_deployed":
        when = backend.next_run(task, now or datetime.now(UTC))
        upcoming = when.astimezone(UTC).isoformat() if when else None
    return TaskStatus(
        task.name,
        task.target,
        task.schedule,
        task.timezone,
        deployed,
        runs[0] if runs else None,
        upcoming,
    )


def statuses(
    paths: list[Path], backends: Mapping[str, Backend], now: datetime | None = None
) -> list[dict[str, Any]]:
    """One row per task file, then one per orphan. Invalid tasks and orphans are
    `{"task", "error": {...}}` rows. Backend errors (e.g. gh not logged in) propagate."""

    def one(path: Path) -> dict[str, Any]:
        try:
            task = load_task(path)
        except UvcronError as e:
            return {"task": path.stem, "error": e.to_dict()}
        return task_status(task, backends[task.target], now).to_dict()

    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(one, paths))
    return rows + _orphans(rows, backends)


def _orphans(rows: list[dict[str, Any]], backends: Mapping[str, Backend]) -> list[dict]:
    known = {(r["task"], r["target"]) for r in rows if "error" not in r}
    invalid = {r["task"] for r in rows if "error" in r}  # can't tell their target
    used = {target for _, target in known}
    found = []
    for target, backend in backends.items():
        try:
            scheduled = backend.scheduled()
        except UvcronError:
            if target in used:
                raise
            continue  # e.g. no GitHub remote in a repo with only local tasks
        for name, fix in sorted(scheduled.items()):
            if (name, target) in known or name in invalid:
                continue
            error = UvcronError(
                "orphan_schedule",
                f"The {target} schedule for {name} still runs, but tasks/{name}.py is gone "
                "or has another target.",
                fix,
            )
            found.append({"task": name, "target": target, "error": error.to_dict()})
    return found


def deploy(path: Path, backends: Mapping[str, Backend]) -> DeployResult:
    """Check the task, deploy it with its target's backend, then refresh TASKS.md."""
    checked = check_task(path)
    if checked.errors:
        raise checked.errors[0]
    task = load_task(path)
    backend = backends[task.target]
    result = backend.deploy(task)
    when = backend.next_run(task, datetime.now(UTC)) if result.active else None
    index = tasks_md.render(sorted(path.parent.glob("*.py")), backends)
    written = write_generated(tasks_md.PATH, index)
    return replace(
        result,
        warnings=checked.warnings + result.warnings,
        tasks_md=written,
        next_run=when.astimezone(UTC).isoformat() if when else None,
    )


def check(paths: list[Path], gh: GitHub) -> list[CheckResult]:
    """check_task for each path, plus where each declared secret is kept: names, never values.

    Locally only the keychain counts, not this shell's environment: the question is whether
    the scheduled run will have the secret, and launchd and GitHub never see this shell.
    A github task's secret also counts if GitHub has it, since deploy uploads the rest.
    Read-only, so an agent can run it before `deploy`.
    """
    on_github: set[str] | UvcronError | None = None
    results = []
    for path in paths:
        checked = check_task(path)
        if not checked.ok:
            results.append(checked)
            continue
        task = load_task(path)
        github = task.target == "github"
        warnings = list(checked.warnings)
        if github and task.secrets and on_github is None:
            try:
                on_github = gh.secret_names()
            except UvcronError as e:
                on_github = e
        where = {}
        for name in task.secrets:
            where[name] = ["keychain"] if keychain.read(name) else []
            if github and isinstance(on_github, set) and name in on_github:
                where[name].append("github")
        if github and isinstance(on_github, UvcronError) and task.secrets:
            warnings.append(on_github)
        if missing := [n for n, w in where.items() if not w]:
            warnings.append(keychain.missing_error(task.name, missing, task.secrets))
        if task.issue_on_failure and not github:
            try:
                gh.repo()
            except UvcronError as e:
                warnings.append(
                    UvcronError(
                        "issue_has_no_repo",
                        f"on_failure opens a GitHub issue, but {e.message}",
                        "add a GitHub remote, or remove on_failure from the header",
                    )
                )
        results.append(replace(checked, warnings=warnings, secrets=where))
    return results


def pick_run(task: Task, backend: Backend, run_id: str | None, failed: bool) -> Run:
    runs = backend.list_runs(task, limit=50)
    if run_id:
        runs = [r for r in runs if r.id == run_id]
    else:
        runs = [r for r in runs if not r.dry_run and (r.status in FAILED or not failed)]
    if runs:
        return runs[0]
    which = f"run {run_id}" if run_id else ("failed run" if failed else "run")
    raise UvcronError(
        "no_runs",
        f"No {which} found for {task.name}.",
        f"dry runs don't count; wait for the schedule, or start a real run with "
        f"`uvcron trigger {task.name}`",
    )


def trigger(task: Task, backend: Backend, wait: bool, dry_run: bool) -> Run | None:
    """Start a run now. With `wait`, follow it until it ends or the task's timeout (plus
    queueing time) passes, and return it as last seen; None if it never showed up.

    The run is the newest one started by hand since the trigger, minus some clock skew:
    `gh workflow run` doesn't say which run it started.
    """
    since = datetime.now(UTC) - timedelta(seconds=30)
    backend.trigger(task, dry_run)
    if not wait:
        return None
    deadline = time.monotonic() + task.timeout_minutes * 60 + 300
    seen = None
    while time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
        seen = next(
            (
                r
                for r in backend.list_runs(task, limit=5)
                if r.event in (None, "workflow_dispatch")
                and r.dry_run == dry_run
                and datetime.fromisoformat(r.started_at) >= since
            ),
            None,
        )
        if seen and seen.status not in PENDING:
            break
    return seen
