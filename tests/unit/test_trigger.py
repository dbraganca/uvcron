import json
import os
import subprocess
import sys
from datetime import UTC, datetime

import pytest
from conftest import FakeGitHub, write_task
from typer.testing import CliRunner

from uvcron import registry
from uvcron.backends.github.backend import GitHubBackend
from uvcron.backends.github.gh import GhRun
from uvcron.backends.local import backend as local_module
from uvcron.backends.local.backend import LocalBackend
from uvcron.cli import app
from uvcron.cli import tasks as cli_tasks
from uvcron.errors import UvcronError
from uvcron.registry import pick_run
from uvcron.runner import running, runs_dir
from uvcron.task import load_task

runner = CliRunner()
GITHUB = '# target = "github"\n'
LOCAL = '# target = "local"\n'
WF = ".github/workflows/uvcron-t.yml"


def now_run(id, status="completed", conclusion="success", event="workflow_dispatch"):
    started = datetime.now(UTC).isoformat()
    return GhRun(id, status, conclusion, started, event, f"https://x/{id}")


class Sequence(FakeGitHub):
    """A workflow on main whose runs change from one poll to the next."""

    def __init__(self, *polls):
        super().__init__(files={(WF, "main"): "x"})
        self.polls = list(polls)

    def list_runs(self, workflow, limit):
        return self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]


@pytest.fixture
def gh_cli(project, monkeypatch):
    """Install a fake GitHub for the CLI; polls don't sleep."""
    monkeypatch.setattr(registry, "POLL_SECONDS", 0)
    write_task(project, "t", "", extra=GITHUB)

    def install(fake):
        monkeypatch.setattr(cli_tasks, "GhCli", lambda: fake)
        return fake

    return install


def test_trigger_github_json(gh_cli):
    fake = gh_cli(FakeGitHub(files={(WF, "main"): "x"}))
    result = runner.invoke(app, ["trigger", "t", "--json"])
    assert result.exit_code == 0, result.stdout
    assert json.loads(result.stdout) == {
        "task": "t",
        "started": True,
        "runs_url": "https://github.com/me/repo/actions/workflows/uvcron-t.yml",
        "run": None,
    }
    assert fake.dispatched == [("uvcron-t.yml", "main")]


def test_trigger_needs_the_workflow_on_main(gh_cli):
    fake = gh_cli(FakeGitHub())
    result = runner.invoke(app, ["trigger", "t", "--json"])
    assert result.exit_code == 2
    assert json.loads(result.stdout)["error"] == "workflow_not_on_default_branch"
    assert fake.dispatched == []


def test_wait_follows_the_new_run_to_its_end(gh_cli):
    old = GhRun("1", "completed", "failure", "2026-01-01T00:00:00Z", "workflow_dispatch", "u")
    scheduled = now_run("2", event="schedule")
    gh_cli(Sequence([old], [now_run("3", "queued", None), old], [now_run("3"), scheduled, old]))
    result = runner.invoke(app, ["trigger", "t", "--wait", "--json"])
    assert result.exit_code == 0, result.stdout
    run = json.loads(result.stdout)["run"]
    assert (run["id"], run["status"]) == ("3", "ok")


def test_wait_exits_1_when_the_run_fails(gh_cli):
    gh_cli(Sequence([now_run("3", "in_progress", None)], [now_run("3", conclusion="failure")]))
    result = runner.invoke(app, ["trigger", "t", "--wait"])
    assert result.exit_code == 1
    assert "failed run 3 https://x/3" in result.stdout


def test_trigger_local_starts_the_loaded_job(project, no_real_launchd, monkeypatch):
    monkeypatch.setattr("sys.platform", "darwin")
    write_task(project, "t", "", extra=LOCAL)
    no_real_launchd.loaded.add("uvcron.repo.t")
    result = runner.invoke(app, ["trigger", "t"])
    assert result.exit_code == 0, result.stdout
    assert no_real_launchd.starts == ["uvcron.repo.t"]
    assert "follow it with `uvcron logs t`" in result.stdout


def test_trigger_local_not_deployed(project, no_real_launchd, monkeypatch):
    monkeypatch.setattr("sys.platform", "darwin")
    write_task(project, "t", "", extra=LOCAL)
    result = runner.invoke(app, ["trigger", "t", "--json"])
    assert result.exit_code == 2
    assert json.loads(result.stdout)["error"] == "not_deployed"
    assert no_real_launchd.starts == []


def test_github_log_of_a_running_run(project):
    task = load_task(write_task(project, "t", "", extra=GITHUB))
    backend = GitHubBackend(FakeGitHub(runs={"uvcron-t.yml": [now_run("3", "in_progress", None)]}))
    run = pick_run(task, backend, None, False)
    with pytest.raises(UvcronError) as e:
        backend.run_log(task, run, failed_only=False)
    assert e.value.code == "run_in_progress"
    assert "https://x/3" in e.value.fix


def mark_running(name, pid):
    runs_dir().mkdir(parents=True, exist_ok=True)
    marker = runs_dir() / f"{name}.running"
    log = str(runs_dir() / name / "now.log")
    marker.write_text(
        json.dumps({"pid": pid, "started_at": "2026-11-20T09:00:00+00:00", "log_path": log})
    )
    return marker


def test_local_run_in_progress_comes_first(project, monkeypatch):
    monkeypatch.setattr(local_module, "local_zone", lambda: None)
    task = load_task(write_task(project, "t", "", extra=LOCAL))
    mark_running("t", os.getpid())  # this process: alive
    runs = LocalBackend(None).list_runs(task, 5)
    assert [(r.status, r.started_at) for r in runs] == [("running", "2026-11-20T09:00:00+00:00")]


def test_marker_of_a_dead_run_is_dropped(project):
    done = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True
    )
    marker = mark_running("t", int(done.stdout))
    assert running("t") is None
    assert not marker.exists()


def dry(id, status="completed", conclusion="success"):
    run = now_run(id, status, conclusion)
    return GhRun(
        *[getattr(run, f) for f in ("id", "status", "conclusion", "created_at", "event", "url")],
        title="uvcron-t (dry run)",
    )


def test_dry_run_dispatches_with_the_input_and_follows_only_dry_runs(gh_cli):
    real = now_run("5")  # a real run started at the same time is not ours
    fake = gh_cli(Sequence([real, dry("6", "in_progress", None)], [real, dry("6")]))
    result = runner.invoke(app, ["trigger", "t", "--dry-run", "--wait", "--json"])
    assert result.exit_code == 0, result.stdout
    run = json.loads(result.stdout)["run"]
    assert (run["id"], run["status"], run["dry_run"]) == ("6", "ok", True)
    assert fake.dispatched == [("uvcron-t.yml", "main", "dry_run")]


def test_status_skips_dry_runs(project):
    path = write_task(project, "t", "", extra=GITHUB)
    fake = FakeGitHub(
        files={(WF, "main"): "x"},
        runs={"uvcron-t.yml": [dry("2"), now_run("1", conclusion="failure")]},
    )
    row = registry.statuses([path], {"github": GitHubBackend(fake)})[0]
    assert (row["last_run"]["id"], row["last_run"]["status"]) == ("1", "failed")


def test_local_dry_run_points_to_uvcron_run(project):
    task = load_task(write_task(project, "l", "", extra=LOCAL))
    with pytest.raises(UvcronError) as e:
        LocalBackend(None).trigger(task, dry_run=True)
    assert e.value.code == "dry_run_runs_here" and "uvcron run l --dry-run" in e.value.fix
