"""macOS launchd: render a task as a LaunchAgent plist, and load it with `launchctl`.

The job calls `uvcron run <task> --json` in the repo root, so timeouts and the run log
work exactly as they do by hand. Tests use a fake `Launchd`, never the real launchctl.
"""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
import time
from pathlib import Path
from typing import Protocol

from uvcron.backends.base import GENERATED_MARK
from uvcron.errors import UvcronError
from uvcron.schedule import to_calendar
from uvcron.task import Task

# launchd jobs don't get the login shell's PATH, so the plist sets one.
BASE_PATH = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin")


def label(task: Task, root: Path) -> str:
    """uvcron.<repo dir>.<task>: unique per checkout, readable in `launchctl list`."""
    return label_prefix(root) + _slug(task.name)


def label_prefix(root: Path) -> str:
    return f"uvcron.{_slug(root.name)}."


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "-", text)


def render(task: Task, root: Path, uvcron: str, uv: str, log: Path) -> str:
    path = [str(Path(uvcron).parent), str(Path(uv).parent), *BASE_PATH]
    env = {"PATH": ":".join(dict.fromkeys(path))}
    if home := os.environ.get("UVCRON_HOME"):
        env["UVCRON_HOME"] = home
    job = {
        "Label": label(task, root),
        "ProgramArguments": [uvcron, "run", task.name, "--json"],
        "WorkingDirectory": str(root),
        "EnvironmentVariables": env,
        "StartCalendarInterval": to_calendar(task.schedule),
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
    }
    text = plistlib.dumps(job, sort_keys=False).decode()
    head, plist_tag, rest = text.partition("<plist")
    comment = [
        f"{GENERATED_MARK} from tasks/{task.name}.py in {root}.",
        f"     To change it, edit the task's header and run `uvcron deploy {task.name}`;",
        "     edits made here are overwritten on the next deploy.",
        f"     Without uvcron, this job is equivalent to: uv run tasks/{task.name}.py",
        f'     Schedule "{task.schedule}" in this Mac\'s time zone. If the Mac is',
        "     asleep at a run time, launchd runs the task once when it wakes.",
    ]
    body = "\n".join(comment).replace("--", "- -")  # XML comments can't contain "--"
    return f"{head}<!-- {body} -->\n{plist_tag}{rest}"


def read_job(plist: Path) -> dict:
    """The job in a plist file; empty if it is missing or unreadable."""
    try:
        return plistlib.loads(plist.read_bytes())
    except (OSError, plistlib.InvalidFileException):
        return {}


class Launchd(Protocol):
    domain: str  # e.g. gui/501

    def is_loaded(self, label: str) -> bool: ...

    def load(self, plist: Path) -> None:
        """Load the job, replacing a loaded job with the same label."""

    def start(self, label: str) -> None:
        """Start a loaded job now; nothing happens if it is already running."""


class Launchctl:
    """launchd through `launchctl`, in the logged-in user's GUI domain."""

    def __init__(self) -> None:
        self.domain = f"gui/{os.getuid()}"

    def is_loaded(self, label: str) -> bool:
        try:
            return self._run("print", f"{self.domain}/{label}").returncode == 0
        except FileNotFoundError:  # no launchctl: not a Mac, so nothing is loaded
            return False

    def load(self, plist: Path) -> None:
        self._run("bootout", f"{self.domain}/{plist.stem}")  # fails harmlessly if not loaded
        # Right after a bootout, bootstrap can fail while launchd finishes; retry once.
        proc = self._run("bootstrap", self.domain, str(plist))
        if proc.returncode != 0:
            time.sleep(1)
            proc = self._run("bootstrap", self.domain, str(plist))
        if proc.returncode != 0:
            raise UvcronError(
                "launchctl_failed",
                f"launchctl couldn't load {plist}: {proc.stderr.strip()}",
                f"check the file with `plutil -lint {plist}`, then run deploy again",
            )

    def start(self, label: str) -> None:
        proc = self._run("kickstart", f"{self.domain}/{label}")
        if proc.returncode != 0:
            raise UvcronError(
                "launchctl_failed",
                f"launchctl couldn't start {label}: {proc.stderr.strip()}",
                "run `uvcron deploy` for the task again, then retry",
            )

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["launchctl", *args], capture_output=True, text=True)
