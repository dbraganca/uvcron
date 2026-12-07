"""Local backend: a launchd job on this Mac runs `uvcron run`; runs are read back from
~/.uvcron/runs/. Good for testing and always-on machines, not a production target.
"""

from __future__ import annotations

import os
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from uvcron import keychain
from uvcron.backends.base import DeployResult, Run, write_generated
from uvcron.backends.local import launchd
from uvcron.backends.local.launchd import Launchd
from uvcron.errors import UvcronError
from uvcron.runner import read_runs, running, runs_dir
from uvcron.schedule import next_run
from uvcron.task import Task

AGENTS_DIR = Path.home() / "Library" / "LaunchAgents"


class LocalBackend:
    def __init__(self, launchctl: Launchd) -> None:
        self.launchctl = launchctl

    def deploy(self, task: Task) -> DeployResult:
        if sys.platform != "darwin":
            raise UvcronError(
                "unsupported_platform",
                "Local schedules use launchd, so they only work on macOS for now.",
                'deploy from a Mac, or set target = "github" in the task header',
            )
        if not task.uvcron.get("schedule"):
            raise UvcronError(
                "schedule_missing",
                f"Task {task.name} has no schedule, so launchd has nothing to run.",
                'add a schedule to the header, e.g. schedule = "0 9 * * 1-5"',
            )
        _check_zone(task)
        secrets = task.uvcron.get("secrets") or {}
        if missing := [n for n in secrets if not keychain.read(n)]:
            raise keychain.missing_error(task.name, missing, secrets)  # launchd has no shell env
        name, plist, content = _job(task)
        root = str(Path.cwd().resolve())
        other = launchd.read_job(plist).get("WorkingDirectory")
        if other is not None and other != root:
            raise UvcronError(
                "label_taken",
                f"{plist} already schedules {task.name} from {other}.",
                f"rename the task, or remove the other job: launchctl bootout "
                f"{self.launchctl.domain}/{name} && rm {plist}",
            )
        (runs_dir() / task.name).mkdir(parents=True, exist_ok=True)
        file = write_generated(plist, content, str(plist))
        if file != "unchanged" or not self.launchctl.is_loaded(name):
            self.launchctl.load(plist)

        scheduler = f"launchd {self.launchctl.domain}"
        return DeployResult(task.name, "local", scheduler, str(plist), file, True)

    def deploy_state(self, task: Task) -> str:
        """`changed` when deploy would write a different job than the one loaded. Code-only
        edits don't count: the job runs the task from the working copy."""
        if sys.platform != "darwin":
            return "not_deployed"
        name = launchd.label(task, Path.cwd().resolve())
        plist = AGENTS_DIR / f"{name}.plist"
        if not plist.is_file() or not self.launchctl.is_loaded(name):
            return "not_deployed"
        if not task.uvcron.get("schedule"):
            return "changed"
        return "deployed" if plist.read_text() == _job(task)[2] else "changed"

    def list_runs(self, task: Task, limit: int) -> list[Run]:
        records = read_runs(task.name, limit)
        if current := running(task.name):
            records.insert(0, current)
        return [
            Run(r["started_at"], r["status"], r["started_at"], log_path=r["log_path"])
            for r in records[:limit]
        ]

    def run_log(self, task: Task, run: Run, failed_only: bool) -> str:
        path = Path(run.log_path or "")
        if not path.is_file():
            raise UvcronError(
                "log_missing",
                f"The log for run {run.id} is gone: {path}.",
                "run the task again with `uvcron run`",
            )
        return path.read_text()

    def trigger(self, task: Task, dry_run: bool = False) -> None:
        if dry_run:
            raise UvcronError(
                "dry_run_runs_here",
                f"{task.name} runs on this Mac, so a dry run here is a dry run on its target.",
                f"run `uvcron run {task.name} --dry-run`",
            )
        name = launchd.label(task, Path.cwd().resolve())
        if sys.platform != "darwin" or not self.launchctl.is_loaded(name):
            raise UvcronError(
                "not_deployed",
                f"Task {task.name} has no launchd job, so there is nothing to start.",
                f"run `uvcron deploy {task.name}`, or `uvcron run {task.name}` to run it here",
            )
        self.launchctl.start(name)

    def next_run(self, task: Task, now: datetime) -> datetime | None:
        """In this Mac's zone, where launchd schedules. A run missed asleep fires on wake."""
        schedule = task.uvcron.get("schedule")
        if not schedule:
            return None
        zone = local_zone()
        return next_run(schedule, now.astimezone(ZoneInfo(zone) if zone else None))

    def runs_url(self, task: Task) -> str | None:
        return None

    def scheduled(self) -> dict[str, str]:
        if sys.platform != "darwin":
            return {}
        root = Path.cwd().resolve()
        prefix = launchd.label_prefix(root)
        found = {}
        for plist in sorted(AGENTS_DIR.glob(f"{prefix}*.plist")):
            if launchd.read_job(plist).get("WorkingDirectory") == str(root):
                fix = f"launchctl bootout {self.launchctl.domain}/{plist.stem}; rm {plist}"
                found[plist.stem.removeprefix(prefix)] = fix
        return found


def local_zone() -> str | None:
    """This machine's IANA zone, which launchd schedules in, from /etc/localtime."""
    try:
        link = os.readlink("/etc/localtime")
    except OSError:
        return None
    _, found, zone = link.partition("zoneinfo/")
    return zone if found else None


def _check_zone(task: Task) -> None:
    want = task.uvcron.get("timezone")
    have = local_zone()
    if not want or want == have or (have and _same_offsets(want, have)):
        return
    raise UvcronError(
        "timezone_not_local",
        f"Task {task.name} is scheduled in {want}, but launchd runs jobs in this Mac's "
        f"time zone ({have or 'unknown'}).",
        f'set timezone = "{have}" and adjust the schedule, or use target = "github"'
        if have
        else 'remove the timezone, or use target = "github"',
    )


def _same_offsets(a: str, b: str) -> bool:
    year = datetime.now(UTC).year
    return all(
        datetime(year, m, 15, 12, tzinfo=ZoneInfo(a)).utcoffset()
        == datetime(year, m, 15, 12, tzinfo=ZoneInfo(b)).utcoffset()
        for m in (1, 7)
    )


def _job(task: Task) -> tuple[str, Path, str]:
    """The job deploy writes for this task from this checkout: label, plist path, content."""
    root = Path.cwd().resolve()
    name = launchd.label(task, root)
    log = runs_dir() / task.name / "launchd.log"
    content = launchd.render(task, root, _exe("uvcron"), _exe("uv"), log)
    return name, AGENTS_DIR / f"{name}.plist", content


def _exe(name: str) -> str:
    """Absolute path for the plist. Symlinks are kept, so upgrades don't break the job."""
    found = shutil.which(name)
    if found is not None:
        return found
    if name == "uv":
        raise UvcronError(
            "uv_not_found",
            "The 'uv' executable was not found on PATH.",
            "install uv: https://docs.astral.sh/uv/getting-started/installation/",
        )
    raise UvcronError(
        "uvcron_not_installed",
        "`uvcron` is not on PATH, so launchd would have nothing to call.",
        "install it as a tool: `uv tool install --editable .` from a uvcron checkout",
    )
