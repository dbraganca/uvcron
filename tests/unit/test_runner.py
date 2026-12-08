import json
import os
import subprocess
import time
from pathlib import Path

import pytest
from conftest import write_task

from uvcron import keychain, runner
from uvcron.errors import UvcronError
from uvcron.runner import run_task, runs_dir
from uvcron.task import load_task

pytest_plugins = []


def test_success_writes_jsonl_and_log(project, fake_uv):
    task = load_task(write_task(project, "ok", "print('hi')\n"))
    record = run_task(task)
    assert (record.status, record.exit_code) == ("ok", 0)
    lines = (runs_dir() / "ok.jsonl").read_text().splitlines()
    assert len(lines) == 1
    data = json.loads(lines[0])
    assert set(data) == {
        "task",
        "started_at",
        "finished_at",
        "duration_s",
        "exit_code",
        "status",
        "log_path",
        "commit",
    }
    assert Path(data["log_path"]).read_text() == "hi\n"


def test_appends_one_line_per_run(project, fake_uv):
    task = load_task(write_task(project, "ok", "pass\n"))
    run_task(task)
    run_task(task)
    assert len((runs_dir() / "ok.jsonl").read_text().splitlines()) == 2


def test_failure(project, fake_uv):
    task = load_task(write_task(project, "bad", "import sys\nsys.exit(3)\n"))
    record = run_task(task)
    assert (record.status, record.exit_code) == ("failed", 3)


def test_timeout_kills_run(project, fake_uv):
    task = load_task(write_task(project, "slow", "import time\ntime.sleep(30)\n"))
    record = run_task(task, timeout_minutes=0.02)
    assert (record.status, record.exit_code) == ("timeout", None)
    assert record.duration_s < 10
    assert json.loads((runs_dir() / "slow.jsonl").read_text())["status"] == "timeout"


def test_a_run_in_progress_leaves_a_marker_until_it_ends(project, fake_uv):
    marker = "pathlib.Path(os.environ['UVCRON_HOME'], 'runs', 'm.running')"
    body = f"import os, pathlib\nprint({marker}.exists())\n"
    record = run_task(load_task(write_task(project, "m", body)))
    assert Path(record.log_path).read_text() == "True\n"
    assert not (runs_dir() / "m.running").exists()


def test_dry_run_sets_the_flag_and_stays_out_of_the_history(project, fake_uv, monkeypatch):
    monkeypatch.delenv("UVCRON_DRY_RUN", raising=False)
    body = "import os\nprint(os.environ.get('UVCRON_DRY_RUN'))\n"
    task = load_task(write_task(project, "d", body))
    assert Path(run_task(task, dry_run=True).log_path).read_text() == "1\n"
    assert not (runs_dir() / "d.jsonl").exists()
    assert Path(run_task(task).log_path).read_text() == "None\n"
    assert len((runs_dir() / "d.jsonl").read_text().splitlines()) == 1


def test_no_git_means_no_commit(monkeypatch):
    def no_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "run", no_git)
    assert runner._head() is None


def test_a_keychain_error_leaves_no_marker(project, fake_uv, monkeypatch):
    def locked(names):
        raise UvcronError("keychain_failed", "locked", "unlock it")

    monkeypatch.setattr(keychain, "lookup", locked)
    with pytest.raises(UvcronError):
        run_task(load_task(write_task(project, "k", "pass\n")))
    assert not (runs_dir() / "k.running").exists()


PEM = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0B\n-----END PRIVATE KEY-----"


def test_a_multi_line_secret_is_masked_line_by_line(project, fake_uv, fake_keychain):
    fake_keychain["KEY"] = PEM
    extra = "#\n# [tool.uvcron.secrets]\n# KEY = {}\n"
    body = "import os\nprint(os.environ['KEY'])\nprint('{')\n"
    record = run_task(load_task(write_task(project, "pem", body, extra=extra)))
    assert Path(record.log_path).read_text() == "***\n***\n***\n{\n"


def test_logs_are_private_to_the_user(project, fake_uv):
    record = run_task(load_task(write_task(project, "p", "pass\n")))
    assert Path(record.log_path).parent.stat().st_mode & 0o777 == 0o700


def test_a_dry_run_keeps_the_marker_of_a_real_run(project, fake_uv):
    task = load_task(write_task(project, "d", "pass\n"))
    run_task(task)  # creates runs/
    marker = runs_dir() / "d.running"
    marker.write_text("{}")
    run_task(task, dry_run=True)
    assert marker.exists()


def test_an_interrupted_run_kills_the_task(project, fake_uv, monkeypatch):
    body = "import os, time\nprint(os.getpid(), flush=True)\ntime.sleep(30)\n"
    task = load_task(write_task(project, "i", body))
    wait = subprocess.Popen.wait

    def interrupted(self, timeout=None):
        if timeout is None:
            return wait(self)
        time.sleep(1)
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_task(task)
    log = next((runs_dir() / "i").glob("*.log"))
    with pytest.raises(ProcessLookupError):
        os.kill(int(log.read_text()), 0)
