import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from uvcron import keychain
from uvcron.backends.github.backend import GitHubBackend
from uvcron.backends.github.gh import Repo
from uvcron.backends.local import backend as local_module
from uvcron.backends.local.backend import LocalBackend
from uvcron.cli import tasks as cli_tasks

HEADER = """# /// script
# [tool.uvcron]
# schedule = "0 9 * * 1"
{extra}# ///
"""


class FakeLaunchd:
    domain = "gui/501"

    def __init__(self):
        self.loaded = set()
        self.loads = []
        self.starts = []

    def is_loaded(self, label):
        return label in self.loaded

    def load(self, plist):
        self.loads.append(plist.stem)
        self.loaded.add(plist.stem)

    def start(self, label):
        self.starts.append(label)


@pytest.fixture(autouse=True)
def no_real_launchd(tmp_path, monkeypatch):
    """No test reads ~/Library/LaunchAgents or calls launchctl."""
    monkeypatch.setattr(local_module, "AGENTS_DIR", tmp_path / "LaunchAgents")
    fake = FakeLaunchd()
    monkeypatch.setattr(cli_tasks, "Launchctl", lambda: fake)
    return fake


class FakeKeychain(dict):
    """Stands in for the `security` CLI: a dict of name -> value."""

    def __call__(self, args, stdin=None):
        name = args[args.index("-a") + 1]
        if args[0] == "find-generic-password":
            if name not in self:
                return subprocess.CompletedProcess(args, 44, "", "")
            return subprocess.CompletedProcess(args, 0, self[name] + "\n", "")
        self[name] = stdin.split("\n")[0]
        return subprocess.CompletedProcess(args, 0, "", "")


@pytest.fixture(autouse=True)
def fake_keychain(monkeypatch):
    """No test reads or writes the real keychain."""
    fake = FakeKeychain()
    monkeypatch.setattr(keychain, "_security", fake)
    return fake


@pytest.fixture
def fake_uv(tmp_path, monkeypatch):
    """Put a stub `uv` on PATH that runs the script with the current Python (no network)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "uv"
    stub.write_text(f'#!/bin/sh\nshift\nexec {sys.executable} "$@"\n')
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


@pytest.fixture
def project(tmp_path, monkeypatch) -> Path:
    """A repo root with tasks/, and an isolated UVCRON_HOME."""
    root = tmp_path / "repo"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.chdir(root)
    monkeypatch.setenv("UVCRON_HOME", str(tmp_path / "home"))
    return root


def write_task(root: Path, name: str, body: str, extra: str = "") -> Path:
    path = root / "tasks" / f"{name}.py"
    path.write_text(HEADER.format(extra=extra) + body)
    return path


class FakeGitHub:
    def __init__(self, secrets=(), files=None, runs=None, logs=None):
        self.secrets = set(secrets)
        self.files = files or {}
        self.runs = runs or {}  # workflow file name -> [GhRun], newest first
        self.logs = logs or {}  # (run id, failed_only) -> text
        self.calls = []
        self.dispatched = []
        self.uploaded = {}
        self.issues = {}  # number -> {"title", "open", "comments"}

    def repo(self):
        return Repo("me/repo", "main")

    def secret_names(self):
        self.calls.append("secret_names")
        return set(self.secrets)

    def set_secret(self, name, value):
        self.uploaded[name] = value
        self.secrets.add(name)

    def file_on_branch(self, path, branch):
        return self.files.get((path, branch))

    def list_dir(self, path, branch):
        self.calls.append("list_dir")
        return [p.rsplit("/", 1)[1] for p, b in self.files if b == branch and p.startswith(path)]

    def list_runs(self, workflow, limit):
        self.calls.append("list_runs")
        return self.runs.get(workflow, [])[:limit]

    def run_log(self, run_id, failed_only):
        return self.logs[(run_id, failed_only)]

    def run_workflow(self, workflow, branch, dry_run=False):
        self.dispatched.append((workflow, branch) + (("dry_run",) if dry_run else ()))

    def open_issue(self, title):
        return next((n for n, i in self.issues.items() if i["title"] == title and i["open"]), None)

    def create_issue(self, title, body):
        number = len(self.issues) + 1
        self.issues[number] = {"title": title, "open": True, "comments": [body]}
        return number

    def comment_issue(self, number, body):
        self.issues[number]["comments"].append(body)

    def close_issue(self, number, comment):
        self.issues[number]["comments"].append(comment)
        self.issues[number]["open"] = False


def backends(gh=None):
    """The CLI's target -> backend mapping, with fakes."""
    return {"local": LocalBackend(FakeLaunchd()), "github": GitHubBackend(gh or FakeGitHub())}
