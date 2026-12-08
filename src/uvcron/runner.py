"""uvcron run: execute a task with a timeout and append a JSON line to its run log.

While a run is going, runs/<task>.running holds its process id, start and log, so a run
in progress doesn't look like no run.

A dry run sets UVCRON_DRY_RUN=1 for the task, which should then read but not write
(no messages sent, nothing moved). It keeps its log but stays out of the run history, so
`status` never mistakes a test for a scheduled run.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from uvcron import keychain
from uvcron.errors import UvcronError
from uvcron.task import Task


@dataclass(frozen=True)
class RunRecord:
    task: str
    started_at: str
    finished_at: str
    duration_s: float
    exit_code: int | None  # None when the run timed out
    status: str  # ok | failed | timeout
    log_path: str
    commit: str | None = None  # the repo's HEAD when the run started, if it is a git repo


def runs_dir() -> Path:
    home = os.environ.get("UVCRON_HOME")
    return (Path(home) if home else Path.home() / ".uvcron") / "runs"


def run_task(task: Task, timeout_minutes: float | None = None, dry_run: bool = False) -> RunRecord:
    if timeout_minutes is None:
        timeout_minutes = task.timeout_minutes

    secrets = keychain.lookup(task.secrets)
    start = datetime.now(UTC)
    commit = _head()
    log_path = runs_dir() / task.name / f"{start.strftime('%Y%m%dT%H%M%S%fZ')}.log"
    log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = runs_dir() / f"{task.name}.running"
    current = {"pid": os.getpid(), "started_at": start.isoformat(), "log_path": str(log_path)}
    if not dry_run:
        marker.write_text(json.dumps(current))
    env = {**os.environ, **secrets, **({"UVCRON_DRY_RUN": "1"} if dry_run else {})}

    try:
        with log_path.open("wb") as log:
            proc = subprocess.Popen(
                ["uv", "run", str(task.path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=env,
                start_new_session=True,  # so a timeout can kill uv and its children
            )
            copy = threading.Thread(target=_copy_masked, args=(proc.stdout, log, secrets))
            copy.start()
            try:
                exit_code: int | None = proc.wait(timeout=timeout_minutes * 60)
                status = "ok" if exit_code == 0 else "failed"
            except subprocess.TimeoutExpired:
                exit_code, status = None, "timeout"
            finally:
                if proc.poll() is None:  # timed out, or uvcron itself was interrupted
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
            copy.join()
    except FileNotFoundError as e:
        raise uv_not_found() from e
    finally:
        if not dry_run:
            marker.unlink(missing_ok=True)

    end = datetime.now(UTC)
    record = RunRecord(
        task=task.name,
        started_at=start.isoformat(),
        finished_at=end.isoformat(),
        duration_s=round((end - start).total_seconds(), 3),
        exit_code=exit_code,
        status=status,
        log_path=str(log_path),
        commit=commit,
    )
    if not dry_run:
        with (runs_dir() / f"{task.name}.jsonl").open("a") as f:
            f.write(json.dumps(asdict(record), separators=(",", ":")) + "\n")
    return record


def uv_not_found() -> UvcronError:
    return UvcronError(
        "uv_not_found",
        "The 'uv' executable was not found on PATH.",
        "install uv: https://docs.astral.sh/uv/getting-started/installation/",
    )


def _head() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    except FileNotFoundError:
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def _copy_masked(stream, log, secrets: dict[str, str]) -> None:
    """Copy the task's output to its log line by line, with secret values replaced."""
    values = sorted(_masks(secrets), key=len, reverse=True)
    for line in iter(stream.readline, b""):
        for value in values:
            line = line.replace(value, b"***")
        log.write(line)
        log.flush()


def _masks(secrets: dict[str, str]) -> set[bytes]:
    """Each value, plus each line of a multi-line one (a PEM key), since output is masked
    line by line. Lines under 8 characters, like a JSON key's braces, give nothing away."""
    lines = (line.strip() for v in secrets.values() for line in v.splitlines())
    return {v.encode() for v in secrets.values()} | {p.encode() for p in lines if len(p) >= 8}


def running(task_name: str) -> dict | None:
    """The run in progress, as a record with status `running`; None if there is none.

    A marker left by a run that died without cleaning up (the machine shut down) is removed.
    """
    marker = runs_dir() / f"{task_name}.running"
    try:
        current = json.loads(marker.read_text())
        os.kill(current["pid"], 0)
    except FileNotFoundError:
        return None
    except PermissionError:
        pass  # alive, but another user's process
    except (ProcessLookupError, ValueError, KeyError, TypeError):
        marker.unlink(missing_ok=True)
        return None
    return {**current, "status": "running"}


def read_runs(task_name: str, limit: int) -> list[dict]:
    """The last `limit` records from a task's run log, newest first."""
    path = runs_dir() / f"{task_name}.jsonl"
    if not path.is_file():
        return []
    records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return list(reversed(records[-limit:]))
