import json
from pathlib import Path

from conftest import write_task
from typer.testing import CliRunner

from uvcron.cli import app

runner = CliRunner()


def test_run_json_shape(project, fake_uv):
    write_task(project, "ok", "print('hi')\n")
    result = runner.invoke(app, ["run", "ok", "--json"])
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert set(data) == {
        "task",
        "started_at",
        "finished_at",
        "duration_s",
        "exit_code",
        "status",
        "log_path",
        "commit",
        "output",
        "issue",
        "secrets_missing",
    }
    assert (data["status"], data["output"]) == ("ok", "hi")


def test_run_failure_exits_1(project, fake_uv):
    write_task(project, "bad", "raise SystemExit(1)\n")
    result = runner.invoke(app, ["run", "bad", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.output)["status"] == "failed"


def test_run_missing_task_error_envelope(project):
    result = runner.invoke(app, ["run", "nope", "--json"])
    assert result.exit_code == 2
    data = json.loads(result.output)
    assert data["error"] == "task_not_found"
    assert data["fix"]


def test_run_bad_header_exits_2(project):
    write_task(project, "typo", "", extra="# shedule = 1\n")
    result = runner.invoke(app, ["run", "typo", "--json"])
    assert result.exit_code == 2
    assert json.loads(result.output)["error"] == "unknown_key"


def test_run_human_output(project, fake_uv):
    write_task(project, "ok", "print('hi')\n")
    result = runner.invoke(app, ["run", "ok"])
    assert result.exit_code == 0
    assert "hi" in result.output


SECRET = '#\n# [tool.uvcron.secrets]\n# SMOKE_TOKEN = { help = "a token" }\n'


def test_real_run_needs_declared_secrets(project, fake_uv, monkeypatch):
    monkeypatch.delenv("SMOKE_TOKEN", raising=False)
    write_task(project, "s", "print('ran')\n", extra=SECRET)
    result = runner.invoke(app, ["run", "s", "--json"])
    assert result.exit_code == 2
    data = json.loads(result.output)
    assert data["error"] == "secrets_missing" and "SMOKE_TOKEN" in data["fix"]


def test_dry_run_starts_without_secrets(project, fake_uv, monkeypatch):
    monkeypatch.delenv("SMOKE_TOKEN", raising=False)
    write_task(project, "s", "print('ran')\n", extra=SECRET)
    result = runner.invoke(app, ["run", "s", "--dry-run", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output)["output"] == "ran"


def test_run_reads_secrets_from_the_keychain_and_masks_them(
    project, fake_uv, monkeypatch, fake_keychain
):
    monkeypatch.delenv("SMOKE_TOKEN", raising=False)
    fake_keychain["SMOKE_TOKEN"] = "s3cr3t-value"
    body = "import os\nprint('token is', os.environ['SMOKE_TOKEN'])\n"
    write_task(project, "s", body, extra=SECRET)
    result = runner.invoke(app, ["run", "s", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["output"] == "token is ***"
    assert "s3cr3t-value" not in Path(data["log_path"]).read_text()


def test_env_value_wins_over_the_keychain(project, fake_uv, monkeypatch, fake_keychain):
    monkeypatch.setenv("SMOKE_TOKEN", "from-env")
    fake_keychain["SMOKE_TOKEN"] = "from-keychain"
    body = "import os\nprint(os.environ['SMOKE_TOKEN'] == 'from-env')\n"
    write_task(project, "s", body, extra=SECRET)
    result = runner.invoke(app, ["run", "s", "--json"])
    assert json.loads(result.output)["output"] == "True"


def test_secrets_set_needs_a_terminal(project, fake_keychain):
    result = runner.invoke(app, ["secrets", "set", "SMOKE_TOKEN", "--json"])
    assert result.exit_code == 2
    data = json.loads(result.output)
    assert data["error"] == "stdin_not_tty" and "uvcron secrets set SMOKE_TOKEN" in data["fix"]
    assert fake_keychain == {}


def test_secrets_set_saves_without_echoing(project, monkeypatch, fake_keychain):
    monkeypatch.setattr("uvcron.cli.tasks._interactive", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda prompt: "typed-value")
    result = runner.invoke(app, ["secrets", "set", "SMOKE_TOKEN", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"secret": "SMOKE_TOKEN", "status": "saved"}
    assert "typed-value" not in result.output
    assert fake_keychain == {"SMOKE_TOKEN": "typed-value"}


def test_secrets_set_rejects_a_bad_name(project):
    result = runner.invoke(app, ["secrets", "set", "lower", "--json"])
    assert json.loads(result.output)["error"] == "invalid_secret_name"


LOCAL_ISSUE = '# target = "local"\n# on_failure = { issue = true }\n'


def test_failed_local_run_opens_then_comments_then_closes_the_issue(project, fake_uv, monkeypatch):
    from conftest import FakeGitHub

    from uvcron.cli import tasks as cli_tasks

    gh = FakeGitHub()
    monkeypatch.setattr(cli_tasks, "GhCli", lambda: gh)
    path = write_task(project, "t", "raise SystemExit(1)\n", extra=LOCAL_ISSUE)
    for expected in ["opened #1", "commented on #1"]:
        result = runner.invoke(app, ["run", "t", "--json"])
        assert (result.exit_code, json.loads(result.output)["issue"]) == (1, expected)
    path.write_text(path.read_text().replace("raise SystemExit(1)", "print('fine')"))
    result = runner.invoke(app, ["run", "t", "--json"])
    assert json.loads(result.output)["issue"] == "closed #1"
    issue = gh.issues[1]
    assert issue["title"] == "uvcron: t is failing" and not issue["open"]
    assert [c.split(":")[0] for c in issue["comments"][1:]] == ["failed again", "Recovered"]
    result = runner.invoke(app, ["run", "t", "--json"])
    assert json.loads(result.output)["issue"] is None


def test_issue_errors_dont_hide_the_run(project, fake_uv, monkeypatch):
    from conftest import FakeGitHub

    from uvcron.cli import tasks as cli_tasks
    from uvcron.errors import UvcronError

    class Offline(FakeGitHub):
        def open_issue(self, title):
            raise UvcronError("gh_failed", "offline", "check the network")

    monkeypatch.setattr(cli_tasks, "GhCli", Offline)
    write_task(project, "t", "raise SystemExit(1)\n", extra=LOCAL_ISSUE)
    data = json.loads(runner.invoke(app, ["run", "t", "--json"]).output)
    assert data["status"] == "failed"
    assert data["issue"].startswith("not updated (gh_failed)")


def test_dry_run_and_github_tasks_leave_issues_alone(project, fake_uv, monkeypatch):
    from uvcron.cli import tasks as cli_tasks

    monkeypatch.setattr(cli_tasks, "GhCli", lambda: (_ for _ in ()).throw(AssertionError))
    write_task(project, "t", "raise SystemExit(1)\n", extra=LOCAL_ISSUE)
    write_task(
        project,
        "g",
        "raise SystemExit(1)\n",
        extra='# target = "github"\n# on_failure = { issue = true }\n',
    )
    assert (
        json.loads(runner.invoke(app, ["run", "t", "--dry-run", "--json"]).output)["issue"] is None
    )
    assert json.loads(runner.invoke(app, ["run", "g", "--json"]).output)["issue"] is None


def test_dry_run_names_missing_secrets(project, fake_uv, fake_keychain):
    fake_keychain["HAVE"] = "x"
    extra = "#\n# [tool.uvcron.secrets]\n# HAVE = {}\n# NEED = {}\n"
    write_task(project, "d", "print('ran')\n", extra=extra)
    data = json.loads(runner.invoke(app, ["run", "d", "--dry-run", "--json"]).output)
    assert (data["status"], data["secrets_missing"]) == ("ok", ["NEED"])


def test_issue_says_what_changed_since_the_last_good_run():
    from uvcron import issues

    assert issues.changes("me/repo", None, "b") == issues.NO_GOOD_RUN
    assert issues.changes("me/repo", "a", "a") == issues.SAME_CODE
    assert issues.changes("me/repo", "a", "b").endswith("https://github.com/me/repo/compare/a...b")
    assert issues.changes("me/repo", "a", None) == ""


def test_issue_without_the_run_commit_makes_no_claim_about_changes():
    from conftest import FakeGitHub

    from uvcron import issues

    gh = FakeGitHub()
    assert issues.report(gh, "t", "failed", "log: x", "a", None) == "opened #1"
    assert issues.report(gh, "t", "failed", "log: y", "a", None) == "commented on #1"
    opened, again = gh.issues[1]["comments"]
    assert opened.endswith("\n\nfailed: log: x")
    assert again == "failed again: log: y"


def test_local_issue_carries_the_compare_link(project, fake_uv, monkeypatch):
    import subprocess

    from conftest import FakeGitHub

    from uvcron.cli import tasks as cli_tasks

    gh = FakeGitHub()
    monkeypatch.setattr(cli_tasks, "GhCli", lambda: gh)
    path = write_task(project, "t", "print('ok')\n", extra=LOCAL_ISSUE)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    subprocess.run(["git", "add", "-A"], cwd=project, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "a"], cwd=project, check=True)
    runner.invoke(app, ["run", "t", "--json"])  # ok at commit a
    path.write_text(path.read_text().replace("print('ok')", "raise SystemExit(1)"))
    subprocess.run([*git, "commit", "-q", "-am", "b"], cwd=project, check=True)
    runner.invoke(app, ["run", "t", "--json"])  # fails at commit b
    assert "/compare/" in gh.issues[1]["comments"][0]


def test_output_that_is_not_utf8_is_still_shown(project, fake_uv):
    write_task(project, "b", "import sys\nsys.stdout.buffer.write(b'caf\\xe9\\n')\n")
    result = runner.invoke(app, ["run", "b", "--json"])
    assert result.exit_code == 0 and json.loads(result.output)["output"] == "caf�"


def test_the_issue_never_shows_local_paths(project, fake_uv, monkeypatch):
    from conftest import FakeGitHub

    from uvcron.cli import tasks as cli_tasks

    gh = FakeGitHub()
    monkeypatch.setattr(cli_tasks, "GhCli", lambda: gh)
    write_task(project, "t", "raise SystemExit(1)\n", extra=LOCAL_ISSUE)
    runner.invoke(app, ["run", "t", "--json"])
    text = "\n".join(gh.issues[1]["comments"])
    assert "uvcron logs t" in text and str(project.parent) not in text
