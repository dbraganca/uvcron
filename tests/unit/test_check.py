import json

import pytest
from conftest import write_task
from typer.testing import CliRunner

from uvcron.cli import app
from uvcron.task import check_task, literal_env_reads, looks_secret

runner = CliRunner()


def codes(result, kind="errors"):
    return [e.code for e in getattr(result, kind)]


def test_collects_every_error(project):
    path = project / "tasks" / "x.py"
    path.write_text(
        '# /// script\n# [tool.uvcron]\n# schedule = "61 * * * *"\n'
        '# timezone = "Europe/Lisbn"\n# target = "gihub"\n# shedule = 1\n# ///\n'
    )
    result = check_task(path)
    assert not result.ok
    assert sorted(codes(result)) == [
        "invalid_schedule",
        "invalid_target",
        "invalid_timezone",
        "unknown_key",
    ]
    tz = next(e for e in result.errors if e.code == "invalid_timezone")
    assert "Europe/Lisbon" in tz.fix


def test_parse_error_is_the_only_error(project):
    path = project / "tasks" / "x.py"
    path.write_text("print(1)\n")
    assert codes(check_task(path)) == ["header_missing"]


def test_syntax_error(project):
    result = check_task(write_task(project, "x", "def (:\n"))
    assert codes(result) == ["task_syntax_error"]


SECRETS = "# [tool.uvcron.secrets]\n# {lines}"


def secrets_task(project, lines: str, body: str = ""):
    return write_task(project, "s", body, extra="#\n" + SECRETS.format(lines=lines) + "\n")


def test_valid_secrets(project):
    path = secrets_task(
        project,
        'SLACK_TOKEN = { help = "Bot token", get = "https://x.test", pattern = "^xoxb-" }',
        'import os\nos.environ["SLACK_TOKEN"]\n',
    )
    result = check_task(path)
    assert result.ok and not result.warnings


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("slack_token = {}", "invalid_secret_name"),
        ("GITHUB_PAT = {}", "invalid_secret_name"),
        ('"TOKEN\\n" = {}', "invalid_secret_name"),
        ('TOKEN = "x"', "invalid_secret"),
        ('TOKEN = { hlp = "x" }', "invalid_secret"),
        ("TOKEN = { help = 1 }", "invalid_secret"),
        ('TOKEN = { pattern = "(" }', "invalid_secret"),
    ],
)
def test_invalid_secrets(project, line, code):
    assert codes(check_task(secrets_task(project, line))) == [code]


def test_secrets_not_a_table(project):
    path = write_task(project, "x", "", extra='# secrets = ["A"]\n')
    assert codes(check_task(path)) == ["invalid_secret"]


def test_undeclared_env_read_warns(project):
    body = 'import os\nos.getenv("API_KEY")\nos.environ.get("HOME")\nos.environ["GITHUB_SHA"]\n'
    result = check_task(write_task(project, "x", body))
    assert result.ok
    assert codes(result, "warnings") == ["env_not_declared"]
    assert "API_KEY" in result.warnings[0].message


def test_undeclared_settings_do_not_warn(project):
    body = 'import os\nos.getenv("DIGEST_DRY_RUN")\nos.environ.get("LOG_LEVEL")\n'
    result = check_task(write_task(project, "x", body))
    assert result.ok and not result.warnings


@pytest.mark.parametrize(
    ("name", "secret"),
    [
        ("API_KEY", True),
        ("SLACK_TOKEN", True),
        ("DATABASE_URL", True),
        ("SENTRY_DSN", True),
        ("db_password", True),
        ("DIGEST_DRY_RUN", False),
        ("LOG_LEVEL", False),
        ("KEYBOARD_LAYOUT", False),
    ],
)
def test_looks_secret(name, secret):
    assert looks_secret(name) is secret


def test_secret_read_through_helper_does_not_warn(project):
    body = 'import os\ndef secret(name):\n    return os.environ.get(name)\nsecret("NOTION_TOKEN")\n'
    result = check_task(secrets_task(project, "NOTION_TOKEN = {}", body))
    assert result.ok and not result.warnings


def test_literal_env_reads():
    source = (
        "import os\nfrom os import environ, getenv\n"
        'os.environ["A"]; os.environ.get("B"); os.getenv("C"); environ["D"]; getenv("E")\n'
        'os.environ.pop("F", None); x = "G"; os.environ[x]; {}.get("H")\n'
    )
    assert literal_env_reads(source) == {"A", "B", "C", "D", "E", "F"}


def test_check_json_shape(project):
    write_task(project, "good", "")
    write_task(project, "bad", "", extra='# target = "gihub"\n')
    result = runner.invoke(app, ["check", "--json"])
    assert result.exit_code == 2
    data = json.loads(result.output)
    assert data["ok"] is False
    assert [t["task"] for t in data["tasks"]] == ["bad", "good"]
    bad = data["tasks"][0]
    assert set(bad) == {"task", "ok", "errors", "warnings", "secrets"}
    assert set(bad["errors"][0]) == {"error", "message", "fix"}


def test_check_one_task_ok(project):
    write_task(project, "good", "")
    result = runner.invoke(app, ["check", "good", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output) == {
        "ok": True,
        "tasks": [{"task": "good", "ok": True, "errors": [], "warnings": [], "secrets": {}}],
    }


def test_warnings_do_not_fail(project):
    write_task(project, "w", 'import os\nos.getenv("API_KEY")\n')
    result = runner.invoke(app, ["check", "--json"])
    assert result.exit_code == 0
    warning = json.loads(result.output)["tasks"][0]["warnings"][0]
    assert set(warning) == {"warning", "message", "fix"}


def test_no_tasks(project):
    result = runner.invoke(app, ["check", "--json"])
    assert result.exit_code == 2
    assert json.loads(result.output)["error"] == "no_tasks"


def test_terminal_output_keeps_brackets(project):
    write_task(project, "w", 'import os\nos.getenv("API_KEY")\n')
    result = runner.invoke(app, ["check"])
    assert "[tool.uvcron.secrets]" in result.output


@pytest.mark.parametrize(
    ("line", "warns"),
    [
        ("npm install -g @anthropic-ai/claude-code@2.1.326", False),
        ("npm install -g @anthropic-ai/claude-code", True),
        ("pip install httpie==3.2.4", False),
        ("pip install httpie", True),
        ("uv tool install ruff", True),
        ("sudo apt-get install -y jq", False),  # not a package manager we check
        ("npm install -g a@1.0.0 && echo done", False),
    ],
)
def test_setup_unpinned_warns(project, line, warns):
    result = check_task(write_task(project, "x", "", extra=f"# setup = [{line!r}]\n"))
    assert result.ok
    assert codes(result, "warnings") == (["setup_unpinned"] if warns else [])


@pytest.mark.parametrize("value", ['"npm i x"', "[1]", '[""]'])
def test_setup_must_be_list_of_commands(project, value):
    result = check_task(write_task(project, "x", "", extra=f"# setup = {value}\n"))
    assert codes(result) == ["invalid_value"]


SECRETS3 = '# target = "github"\n#\n# [tool.uvcron.secrets]\n# A = {}\n# B = {}\n# C = {}\n'


def test_check_shows_where_each_secret_is(project, monkeypatch, fake_keychain):
    from conftest import FakeGitHub

    from uvcron.cli import tasks as cli_tasks

    monkeypatch.setattr(cli_tasks, "GhCli", lambda: FakeGitHub(secrets={"B"}))
    fake_keychain["A"] = "value-a"
    fake_keychain["B"] = "value-b"
    write_task(project, "s", "", extra=SECRETS3)
    result = runner.invoke(app, ["check", "s", "--json"])
    assert result.exit_code == 0  # missing secrets warn; deploy is where they block
    task = json.loads(result.output)["tasks"][0]
    assert task["secrets"] == {"A": ["keychain"], "B": ["keychain", "github"], "C": []}
    warning = task["warnings"][0]
    assert warning["warning"] == "secrets_missing" and "uvcron secrets set C" in warning["fix"]
    assert "value-" not in result.output


def test_check_warns_when_github_cant_be_read(project, monkeypatch):
    from conftest import FakeGitHub

    from uvcron.cli import tasks as cli_tasks
    from uvcron.errors import UvcronError

    class LoggedOut(FakeGitHub):
        def secret_names(self):
            raise UvcronError(
                "gh_not_authenticated", "`gh` is not logged in.", "run `gh auth login`"
            )

    monkeypatch.setattr(cli_tasks, "GhCli", LoggedOut)
    write_task(project, "s", "", extra=SECRETS3)
    codes = [
        w["warning"]
        for w in json.loads(runner.invoke(app, ["check", "--json"]).output)["tasks"][0]["warnings"]
    ]
    assert codes == ["gh_not_authenticated", "secrets_missing"]


def test_check_warns_about_an_issue_with_no_repo(project, monkeypatch):
    from conftest import FakeGitHub

    from uvcron.cli import tasks as cli_tasks
    from uvcron.errors import UvcronError

    class NoRemote(FakeGitHub):
        def repo(self):
            raise UvcronError("no_github_repo", "this directory has no GitHub remote.", "add one")

    monkeypatch.setattr(cli_tasks, "GhCli", NoRemote)
    write_task(project, "l", "", extra='# target = "local"\n# on_failure = { issue = true }\n')
    data = json.loads(runner.invoke(app, ["check", "--json"]).output)
    assert [w["warning"] for w in data["tasks"][0]["warnings"]] == ["issue_has_no_repo"]


def test_a_schedule_github_cant_run_fails_check_not_deploy(project):
    path = write_task(project, "t", "", extra='# target = "github"\n# timezone = "Europe/Berlin"\n')
    path.write_text(path.read_text().replace("0 9 * * 1", "0 */2 * * *"))
    assert codes(check_task(path)) == ["schedule_not_convertible"]


def test_a_locked_keychain_is_an_error_not_a_traceback(project, monkeypatch):
    from uvcron import keychain
    from uvcron.errors import UvcronError

    def locked(name):
        raise UvcronError("keychain_failed", "locked", "unlock it")

    monkeypatch.setattr(keychain, "read", locked)
    secrets_task(project, "A = {}")
    result = runner.invoke(app, ["check", "--json"])
    assert (result.exit_code, json.loads(result.output)["error"]) == (2, "keychain_failed")
