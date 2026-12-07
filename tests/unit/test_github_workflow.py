import os
from pathlib import Path

import pytest
import yaml
from conftest import write_task

from uvcron.backends.github.workflow import render, workflow_path
from uvcron.errors import UvcronError
from uvcron.schedule import to_utc
from uvcron.task import check_task, load_task

GOLDEN = Path(__file__).parent.parent / "golden"
CASES = sorted(p.stem for p in (GOLDEN / "tasks").glob("*.py"))


@pytest.mark.parametrize("name", CASES)
def test_golden(name):
    """Set UPDATE_GOLDEN=1 to rewrite the expected files after a deliberate change."""
    task = load_task(GOLDEN / "tasks" / f"{name}.py")
    out = render(task, year=2026)
    expected = GOLDEN / f"uvcron-{name}.yml"
    if os.environ.get("UPDATE_GOLDEN"):
        expected.write_text(out)
    assert out == expected.read_text()


@pytest.mark.parametrize("name", CASES)
def test_golden_is_valid_workflow(name):
    data = yaml.safe_load((GOLDEN / f"uvcron-{name}.yml").read_text())
    on = data[True]  # YAML 1.1 reads the key `on` as a boolean
    assert "workflow_dispatch" in on
    job = data["jobs"]["run"]
    issue = load_task(GOLDEN / "tasks" / f"{name}.py").issue_on_failure
    extra = {"issues": "write", "actions": "read"} if issue else {}
    assert data["permissions"] == {"contents": "read", **extra}
    run = next(s for s in job["steps"] if s.get("name") == f"Run {name}")
    assert run["run"].endswith(f"uv run tasks/{name}.py")
    assert "timeout-minutes" in run and "timeout-minutes" not in job
    reports = [s["if"] for s in job["steps"] if s.get("if")]
    expected = ["failure() && !inputs.dry_run", "success() && !inputs.dry_run"]
    assert reports == (expected if issue else [])


def test_on_failure_accepts_only_issue(project):
    for value, ok in [
        ("{ issue = true }", True),
        ("{ slack = true }", False),
        ('{ issue = "yes" }', False),
        ("true", False),
    ]:
        path = write_task(project, "f", "", extra=f"# on_failure = {value}\n")
        codes = [e.code for e in check_task(path).errors]
        assert (codes == []) == ok, (value, codes)


def test_secrets_only_declared_ones(project):
    path = write_task(
        project, "s", "", extra="#\n# [tool.uvcron.secrets]\n# A_KEY = {}\n# B_KEY = {}\n"
    )
    data = yaml.safe_load(render(load_task(path)))
    assert data["jobs"]["run"]["steps"][-1]["env"] == {
        "A_KEY": "${{ secrets.A_KEY }}",
        "B_KEY": "${{ secrets.B_KEY }}",
    }


def test_dry_run_input(project):
    data = yaml.safe_load(render(load_task(write_task(project, "n", ""))))
    assert data[True]["workflow_dispatch"]["inputs"]["dry_run"]["type"] == "boolean"
    step = data["jobs"]["run"]["steps"][-1]
    assert "env" not in step  # UVCRON_DRY_RUN is absent on real runs, as locally
    assert step["run"] == "${{ inputs.dry_run && 'UVCRON_DRY_RUN=1 ' || '' }}uv run tasks/n.py"
    assert data["run-name"] == "${{ inputs.dry_run && 'uvcron-n (dry run)' || 'uvcron-n' }}"


def test_workflow_path(project):
    assert workflow_path(load_task(write_task(project, "x", ""))) == (
        ".github/workflows/uvcron-x.yml"
    )


@pytest.mark.parametrize(
    ("expr", "offset", "expected"),
    [
        ("0 16 * * 5", 0, ["0 16 * * 5"]),
        ("0 8 * * 1-5", 540, ["0 23 * * 0-4"]),  # Tokyo: previous day in UTC
        ("0 22 * * 6", -180, ["0 1 * * 0"]),  # Saturday wraps to Sunday
        ("30 9 * * 1", 330, ["0 4 * * 1"]),  # half-hour offset
        ("0 0,12 * * *", -300, ["0 5,17 * * *"]),
        ("0 1,9 * * 1", 120, ["0 23 * * 0", "0 7 * * 1"]),  # split across midnight
        ("15 * * * *", 60, ["15 * * * *"]),
        ("0 9-11 1 * *", 60, ["0 8-10 1 * *"]),
    ],
)
def test_to_utc(expr, offset, expected):
    assert to_utc(expr, offset) == expected


@pytest.mark.parametrize(
    ("expr", "offset"),
    [
        ("0 */2 * * *", 60),
        ("0-30 9 * * *", 330),
        ("0 0 1 * *", 60),
        ("0 0 * * */2", 60),
    ],
)
def test_to_utc_unsupported(expr, offset):
    with pytest.raises(UvcronError) as exc:
        to_utc(expr, offset)
    assert exc.value.code == "schedule_not_convertible"


def test_setup_lines_become_steps_before_the_task(project):
    path = write_task(project, "c", "", extra='# setup = ["npm i -g a@1.0.0", "echo ok: yes"]\n')
    steps = yaml.safe_load(render(load_task(path)))["jobs"]["run"]["steps"]
    assert [s.get("run") for s in steps[2:]] == [
        "npm i -g a@1.0.0\n",
        "echo ok: yes\n",
        "${{ inputs.dry_run && 'UVCRON_DRY_RUN=1 ' || '' }}uv run tasks/c.py",
    ]
