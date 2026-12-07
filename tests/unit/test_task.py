import pytest
from conftest import write_task

from uvcron.errors import UvcronError
from uvcron.task import find_task, load_task


def test_parses_header(project):
    path = write_task(project, "t", "print(1)\n", extra='# timezone = "UTC"\n# timeout = 5\n')
    task = load_task(path)
    assert task.name == "t"
    assert task.uvcron == {"schedule": "0 9 * * 1", "timezone": "UTC", "timeout": 5}
    assert task.timeout_minutes == 5


def test_header_with_dependencies_parses(project):
    path = project / "tasks" / "d.py"
    path.write_text(
        '# /// script\n# dependencies = ["httpx"]\n#\n# [tool.uvcron]\n# target = "github"\n# ///\n'
    )
    assert load_task(path).target == "github"


def code_of(path) -> UvcronError:
    with pytest.raises(UvcronError) as exc:
        load_task(path)
    return exc.value


def test_missing_header(project):
    path = project / "tasks" / "x.py"
    path.write_text("print(1)\n")
    assert code_of(path).code == "header_missing"


def test_missing_uvcron_table(project):
    path = project / "tasks" / "x.py"
    path.write_text("# /// script\n# dependencies = []\n# ///\n")
    assert code_of(path).code == "uvcron_table_missing"


def test_invalid_toml(project):
    path = project / "tasks" / "x.py"
    path.write_text("# /// script\n# [tool.uvcron\n# ///\n")
    assert code_of(path).code == "header_invalid_toml"


def test_typo_suggests_key(project):
    path = write_task(project, "x", "", extra='# shedule = "0 9 * * 1"\n')
    err = code_of(path)
    assert err.code == "unknown_key"
    assert "did you mean 'schedule'" in err.fix


def test_unknown_key_without_close_match(project):
    err = code_of(write_task(project, "x", "", extra="# zzzzzz = 1\n"))
    assert err.code == "unknown_key"
    assert "use one of" in err.fix


def test_bad_schedule(project):
    path = project / "tasks" / "x.py"
    path.write_text('# /// script\n# [tool.uvcron]\n# schedule = "every friday"\n# ///\n')
    assert code_of(path).code == "invalid_schedule"


def test_target_typo(project):
    err = code_of(write_task(project, "x", "", extra='# target = "gihub"\n'))
    assert err.code == "invalid_target"
    assert "did you mean 'github'" in err.fix


@pytest.mark.parametrize("value", ["0", "-1", '"5"', "true"])
def test_bad_timeout(project, value):
    err = code_of(write_task(project, "x", "", extra=f"# timeout = {value}\n"))
    assert err.code == "invalid_value"


def test_find_task_missing(project):
    with pytest.raises(UvcronError) as exc:
        find_task("nope", project / "tasks")
    assert exc.value.code == "task_not_found"


@pytest.mark.parametrize("given", ["t", "t.py", "tasks/t.py", "./tasks/t.py"])
def test_find_task_takes_a_name_or_its_file(project, given):
    write_task(project, "t", "")
    assert find_task(given, project / "tasks") == project / "tasks" / "t.py"
