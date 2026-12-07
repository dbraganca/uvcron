"""GitHub Actions backend: one generated workflow per task, runs and logs read with `gh`.

Deploy uploads the declared secrets GitHub lacks from the local keychain, and never
replaces one GitHub already has. It never pushes commits; that step is reported as the fix.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from uvcron import keychain
from uvcron.backends.base import PENDING, DeployResult, Run, write_generated
from uvcron.backends.github.gh import GhRun, GitHub
from uvcron.backends.github.workflow import DRY_RUN_TITLE, render, standard_offset, workflow_path
from uvcron.errors import UvcronError
from uvcron.schedule import next_run, to_utc
from uvcron.task import Task

_WORKFLOW = re.compile(r"^uvcron-(.+)\.yml$")
_TIMESTAMP = re.compile(r"^﻿?\d{4}-\d\d-\d\dT[\d:.]+Z ?")
_CONCLUSIONS = {"success": "ok", "failure": "failed", "timed_out": "timeout"}


class GitHubBackend:
    def __init__(self, gh: GitHub) -> None:
        self.gh = gh

    def deploy(self, task: Task) -> DeployResult:
        repo = self.gh.repo()
        secrets: dict[str, dict[str, str]] = task.uvcron.get("secrets") or {}
        missing = sorted(set(secrets) - self.gh.secret_names())
        values = {name: keychain.read(name) for name in missing}
        if absent := [name for name, value in values.items() if not value]:
            raise keychain.missing_error(task.name, absent, secrets)
        for name, value in values.items():
            self.gh.set_secret(name, value)

        rel = workflow_path(task)
        content = render(task)
        file = write_generated(Path(rel), content, rel)
        active = self.gh.file_on_branch(rel, repo.default_branch) == content
        nxt = None
        if not active:
            nxt = UvcronError(
                "workflow_not_on_default_branch",
                f"{rel} is not on {repo.default_branch} in this version, so GitHub won't run it.",
                f"commit {rel}, tasks/{task.name}.py and TASKS.md, then merge them into "
                f"{repo.default_branch}",
            )
        return DeployResult(
            task.name, "github", repo.name, rel, file, active, nxt, secrets_uploaded=missing
        )

    def deploy_state(self, task: Task) -> str:
        """`changed` when deploy would write a different workflow than the default branch has.
        Code-only edits don't count: GitHub runs the task file from the same commit."""
        text = self.gh.file_on_branch(workflow_path(task), self.gh.repo().default_branch)
        if text is None:
            return "not_deployed"
        return "deployed" if text == render(task) else "changed"

    def list_runs(self, task: Task, limit: int) -> list[Run]:
        return [_from_gh(r) for r in self.gh.list_runs(Path(workflow_path(task)).name, limit)]

    def run_log(self, task: Task, run: Run, failed_only: bool) -> str:
        if run.status in PENDING:
            raise UvcronError(
                "run_in_progress",
                f"Run {run.id} of {task.name} is {run.status}; GitHub shares its log when it ends.",
                f"watch it at {run.url}, then run `uvcron logs {task.name}` again",
            )
        text = self.gh.run_log(run.id, failed_only)
        return text if failed_only else _task_step(text, f"Run {task.name}")

    def trigger(self, task: Task, dry_run: bool = False) -> None:
        rel = workflow_path(task)
        branch = self.gh.repo().default_branch
        if self.gh.file_on_branch(rel, branch) is None:
            raise UvcronError(
                "workflow_not_on_default_branch",
                f"{rel} is not on {branch}, so GitHub has nothing to run.",
                f"run `uvcron deploy {task.name}`, then merge {rel} into {branch}",
            )
        self.gh.run_workflow(Path(rel).name, branch, dry_run)

    def next_run(self, task: Task, now: datetime) -> datetime | None:
        """From the workflow's UTC cron lines; GitHub may start a run later under load."""
        schedule = task.uvcron.get("schedule")
        if not schedule:
            return None
        offset = standard_offset(task.uvcron.get("timezone"), now.year)
        times = [next_run(line, now.astimezone(UTC)) for line in to_utc(schedule, offset)]
        return min((t for t in times if t), default=None)

    def runs_url(self, task: Task) -> str | None:
        return f"https://github.com/{self.gh.repo().name}/actions/workflows/uvcron-{task.name}.yml"

    def scheduled(self) -> dict[str, str]:
        branch = self.gh.repo().default_branch
        found = {}
        for file in self.gh.list_dir(".github/workflows", branch):
            if m := _WORKFLOW.match(file):
                found[m.group(1)] = f"git rm .github/workflows/{file}, then merge into {branch}"
        return found


def _task_step(text: str, step: str) -> str:
    """Only the task's own step from a `gh run view --log` dump, without its columns.

    Lines look like "<job>\\t<step>\\t<timestamp> <output>". Falls back to the whole log
    if the step isn't there (a run that failed before reaching it).
    """
    out = []
    for line in text.splitlines():
        parts = line.split("\t", 2)
        if len(parts) == 3 and parts[1] == step:
            out.append(_TIMESTAMP.sub("", parts[2], count=1))
    return "\n".join(out) if out else text


def _from_gh(r: GhRun) -> Run:
    if r.status != "completed":
        status = "running" if r.status == "in_progress" else "queued"
    else:
        status = _CONCLUSIONS.get(r.conclusion or "", r.conclusion or "unknown")
    dry = r.title.endswith(DRY_RUN_TITLE)
    return Run(r.id, status, r.created_at, url=r.url, event=r.event, dry_run=dry)
