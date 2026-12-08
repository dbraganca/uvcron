import json
from datetime import UTC, datetime

import pytest
from conftest import FakeGitHub, FakeLaunchd, backends, write_task
from typer.testing import CliRunner

from uvcron.backends.github.backend import GitHubBackend
from uvcron.backends.github.gh import GhRun
from uvcron.backends.github.workflow import render
from uvcron.backends.local.backend import LocalBackend
from uvcron.cli import app
from uvcron.cli import tasks as cli_tasks
from uvcron.errors import UvcronError
from uvcron.registry import pick_run, statuses, task_status
from uvcron.task import load_task

runner = CliRunner()
GITHUB = '# target = "github"\n'
WF = ".github/workflows/uvcron-t.yml"


def gh_run(id, conclusion="success", status="completed"):
    return GhRun(id, status, conclusion, f"2026-11-1{id}T16:00:00Z", "schedule", f"https://x/{id}")


def gh(**kw):
    return GitHubBackend(FakeGitHub(**kw))


@pytest.fixture
def gh_task(project):
    return load_task(write_task(project, "t", "", extra=GITHUB))


def test_github_status_deployed_with_last_run(gh_task):
    fake = FakeGitHub(
        files={(WF, "main"): render(gh_task)},
        runs={"uvcron-t.yml": [gh_run("2", "failure"), gh_run("1")]},
    )
    s = task_status(gh_task, GitHubBackend(fake))
    assert s.deployed == "deployed"
    assert (s.last_run.id, s.last_run.status, s.last_run.url) == ("2", "failed", "https://x/2")


def test_github_status_changed_and_not_deployed(project, gh_task):
    old = render(gh_task)
    path = project / "tasks" / "t.py"
    path.write_text(path.read_text() + "print(1)\n")  # code only: GitHub runs it from main
    assert task_status(load_task(path), gh(files={(WF, "main"): old})).deployed == "deployed"
    path.write_text(path.read_text().replace("0 9 * * 1", "0 10 * * 1"))
    edited = load_task(path)
    assert task_status(edited, gh(files={(WF, "main"): old})).deployed == "changed"
    assert task_status(edited, gh()).deployed == "not_deployed"
    assert task_status(edited, gh()).last_run is None


@pytest.mark.parametrize(
    ("status", "conclusion", "expected"),
    [
        ("completed", "timed_out", "timeout"),
        ("completed", "cancelled", "cancelled"),
        ("in_progress", None, "running"),
        ("queued", None, "queued"),
    ],
)
def test_github_run_status_mapping(gh_task, status, conclusion, expected):
    fake = FakeGitHub(runs={"uvcron-t.yml": [gh_run("1", conclusion, status)]})
    assert task_status(gh_task, GitHubBackend(fake)).last_run.status == expected


def test_local_status_reads_run_log(project, tmp_path):
    task = load_task(write_task(project, "l", "", extra='# target = "local"\n'))
    runs = tmp_path / "home" / "runs"
    runs.mkdir(parents=True)
    rec = {"started_at": "2026-11-17T09:00:00Z", "status": "ok", "log_path": "/x.log"}
    (runs / "l.jsonl").write_text(json.dumps(rec) + "\n")
    s = task_status(task, LocalBackend(FakeLaunchd()))
    assert (s.last_run.status, s.last_run.log_path) == ("ok", "/x.log")


def test_pick_run_failed_and_by_id(gh_task):
    fake = FakeGitHub(runs={"uvcron-t.yml": [gh_run("3"), gh_run("2", "failure"), gh_run("1")]})
    assert pick_run(gh_task, GitHubBackend(fake), None, failed=False).id == "3"
    assert pick_run(gh_task, GitHubBackend(fake), None, failed=True).id == "2"
    assert pick_run(gh_task, GitHubBackend(fake), "1", failed=False).id == "1"


def test_logs_skip_dry_runs_unless_asked_by_id(gh_task):
    dry = GhRun("4", "completed", "failure", "2026-11-14T16:00:00Z", "x", "u", "t (dry run)")
    fake = FakeGitHub(runs={"uvcron-t.yml": [dry, gh_run("3", "failure")]})
    assert pick_run(gh_task, GitHubBackend(fake), None, failed=True).id == "3"
    assert pick_run(gh_task, GitHubBackend(fake), "4", failed=False).id == "4"


def test_pick_run_none(gh_task):
    with pytest.raises(UvcronError) as e:
        pick_run(gh_task, gh(), None, failed=True)
    assert e.value.code == "no_runs"
    assert "`uvcron trigger t`" in e.value.fix


GH_LOG = (
    "run\tSet up job\t2026-11-17T19:11:50.1Z Current runner version\n"
    "run\tRun t\t﻿2026-11-17T19:12:00.1Z hello\n"
    "run\tRun t\t2026-11-17T19:12:01.1Z ok\n"
    "run\tComplete job\t2026-11-17T19:13:00.1Z Cleaning up\n"
)


def test_github_log_keeps_only_the_task_step(gh_task):
    backend = gh(logs={("1", False): GH_LOG})
    assert backend.run_log(gh_task, gh_run("1"), failed_only=False) == "hello\nok"


def test_github_failed_log_is_passed_through(gh_task):
    backend = gh(logs={("1", True): "run\tsetup\tboom"})
    assert backend.run_log(gh_task, gh_run("1"), failed_only=True) == "run\tsetup\tboom"


def test_status_json_shape_and_exit(project, monkeypatch):
    write_task(project, "t", "", extra=GITHUB)
    write_task(project, "bad", "", extra='# target = "gihub"\n')
    fake = FakeGitHub(runs={"uvcron-t.yml": [gh_run("1", "failure")]})
    monkeypatch.setattr(cli_tasks, "GhCli", lambda: fake)
    result = runner.invoke(app, ["status", "--json"])
    assert result.exit_code == 2  # an invalid task outranks a failed run
    data = json.loads(result.stdout)
    assert data["ok"] is False
    bad, good = data["tasks"]
    assert (
        bad == {"task": "bad", "error": bad["error"]} and bad["error"]["error"] == "invalid_target"
    )
    assert set(good) == {
        "task",
        "target",
        "schedule",
        "timezone",
        "deployed",
        "last_run",
        "next_run",
    }
    assert good["last_run"]["status"] == "failed"


def test_status_exit_1_on_failed_run(project, monkeypatch):
    write_task(project, "t", "", extra=GITHUB)
    fake = FakeGitHub(runs={"uvcron-t.yml": [gh_run("1", "failure")]})
    monkeypatch.setattr(cli_tasks, "GhCli", lambda: fake)
    assert runner.invoke(app, ["status"]).exit_code == 1


def test_logs_json_shape(project, monkeypatch):
    write_task(project, "t", "", extra=GITHUB)
    fake = FakeGitHub(runs={"uvcron-t.yml": [gh_run("1")]}, logs={("1", False): GH_LOG})
    monkeypatch.setattr(cli_tasks, "GhCli", lambda: fake)
    result = runner.invoke(app, ["logs", "t", "--json", "--lines", "1"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert set(data) == {"task", "run", "truncated", "log"}
    assert (data["log"], data["truncated"], data["run"]["id"]) == ("ok", True, "1")


def test_logs_no_runs_is_an_error(project, monkeypatch):
    write_task(project, "t", "", extra=GITHUB)
    monkeypatch.setattr(cli_tasks, "GhCli", lambda: FakeGitHub())
    result = runner.invoke(app, ["logs", "t", "--json"])
    assert result.exit_code == 2
    assert json.loads(result.stdout)["error"] == "no_runs"


def test_local_logs_end_to_end(project, fake_uv, monkeypatch):
    write_task(project, "l", 'print("from the task")\n', extra='# target = "local"\n')
    assert runner.invoke(app, ["run", "l"]).exit_code == 0
    monkeypatch.setattr(cli_tasks, "GhCli", lambda: FakeGitHub())
    data = json.loads(runner.invoke(app, ["logs", "l", "--json"]).stdout)
    assert "from the task" in data["log"]
    assert data["run"]["status"] == "ok"


NOW = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)  # a Wednesday, during summer time


def test_github_next_run_uses_the_workflow_utc_lines(project):
    # 09:00 Lisbon is 09:00 UTC in standard time, so in summer GitHub runs at 10:00 local.
    extra = GITHUB + '# timezone = "Europe/Lisbon"\n'
    task = load_task(write_task(project, "t", "", extra=extra))
    when = gh().next_run(task, NOW)
    assert when.astimezone(UTC).isoformat() == "2026-07-06T09:00:00+00:00"


def test_next_run_only_when_deployed(gh_task):
    deployed = gh(files={(WF, "main"): render(gh_task)})
    assert task_status(gh_task, deployed, NOW).next_run == "2026-07-06T09:00:00+00:00"
    assert task_status(gh_task, gh(), NOW).next_run is None


def test_orphan_github_workflow(project, gh_task):
    other = ".github/workflows/uvcron-old.yml"
    backends_ = backends(FakeGitHub(files={(WF, "main"): "x", (other, "main"): "y"}))
    rows = statuses([project / "tasks" / "t.py"], backends_, NOW)
    assert [r["task"] for r in rows] == ["t", "old"]
    orphan = rows[1]
    assert (orphan["target"], orphan["error"]["error"]) == ("github", "orphan_schedule")
    assert orphan["error"]["fix"] == "git rm .github/workflows/uvcron-old.yml, then merge into main"


def test_task_moved_to_local_leaves_a_github_orphan(project):
    path = write_task(project, "t", "", extra='# target = "local"\n')
    rows = statuses([path], backends(FakeGitHub(files={(WF, "main"): "x"})), NOW)
    assert [(r["task"], r.get("target"), "error" in r) for r in rows] == [
        ("t", "local", False),
        ("t", "github", True),
    ]


def test_invalid_task_is_not_called_an_orphan(project):
    path = write_task(project, "t", "", extra='# target = "gihub"\n')
    rows = statuses([path], backends(FakeGitHub(files={(WF, "main"): "x"})), NOW)
    assert [r["error"]["error"] for r in rows] == ["invalid_target"]


class NoGitHub(FakeGitHub):
    def repo(self):
        raise UvcronError("no_github_repo", "no remote", "add one")


def test_local_only_repo_without_github_still_works(project):
    path = write_task(project, "l", "", extra='# target = "local"\n')
    rows = statuses([path], backends(NoGitHub()), NOW)
    assert [r["task"] for r in rows] == ["l"]


def test_github_errors_still_surface_for_github_tasks(project, gh_task):
    with pytest.raises(UvcronError):
        statuses([project / "tasks" / "t.py"], backends(NoGitHub()), NOW)


def test_status_exit_2_on_orphan(project, monkeypatch):
    write_task(project, "t", "", extra=GITHUB)
    other = ".github/workflows/uvcron-old.yml"
    fake = FakeGitHub(files={(other, "main"): "y"})
    monkeypatch.setattr(cli_tasks, "GhCli", lambda: fake)
    result = runner.invoke(app, ["status"])
    assert result.exit_code == 2
    assert "orphan old: remove it with: git rm" in result.stdout
