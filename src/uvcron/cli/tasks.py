"""The uvcron commands: each prints Rich text, or compact JSON with --json."""

from __future__ import annotations

import getpass
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import typer
from rich.markup import escape
from rich.table import Table

from uvcron import issues, keychain
from uvcron.backends.base import Backend
from uvcron.backends.github.backend import GitHubBackend
from uvcron.backends.github.gh import GhCli
from uvcron.backends.local.backend import LocalBackend
from uvcron.backends.local.launchd import Launchctl
from uvcron.cli.output import console, emit_json, exit_on_error, print_problem
from uvcron.errors import UvcronError
from uvcron.init import install_skill
from uvcron.registry import FAILED, pick_run, statuses
from uvcron.registry import check as check_tasks
from uvcron.registry import deploy as deploy_task
from uvcron.registry import trigger as trigger_task
from uvcron.runner import run_task
from uvcron.task import SECRET_NAME, Task, all_tasks, find_task, load_task

OUTPUT_LINES = 40  # of the task's output in `run --json`; the full log is at log_path


def _backends() -> dict[str, Backend]:
    """One backend per target. Cheap to build: nothing calls out until a method runs."""
    return {"local": LocalBackend(Launchctl()), "github": GitHubBackend(GhCli())}


def init(
    json_out: Annotated[bool, typer.Option("--json", help="Compact JSON output.")] = False,
) -> None:
    """Install the uvcron skill for coding agents in this repo. Safe to run again."""
    with exit_on_error(json_out):
        result = install_skill()
    if json_out:
        emit_json(result)
    else:
        console.print(f"[green]{result['file']}[/green] {result['skill']}", highlight=False)
        console.print(
            f"[green]{result['link']}[/green] {result['claude_link']} (for Claude Code)",
            highlight=False,
        )
        console.print("commit both, so every teammate's agent finds the skill", markup=False)
    raise typer.Exit(0)


def run(
    task: Annotated[str, typer.Argument(help="Task name: runs tasks/<task>.py")],
    timeout: Annotated[
        float | None, typer.Option(help="Timeout in minutes (overrides the task header).")
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Set UVCRON_DRY_RUN=1 for the task, and keep the run out of its history.",
        ),
    ] = False,
    json_out: Annotated[bool, typer.Option("--json", help="Compact JSON output.")] = False,
) -> None:
    """Run a task once, with a timeout, and append the result to its run log."""
    with exit_on_error(json_out):
        loaded = load_task(find_task(task))
        missing = _missing_secrets(loaded)
        if missing and not dry_run:
            raise keychain.missing_error(loaded.name, missing, loaded.secrets)
        record = run_task(loaded, timeout, dry_run)

    issue = None
    if not dry_run and loaded.issue_on_failure and loaded.target == "local":
        issue = issues.after_local_run(loaded, record, GhCli())

    output = Path(record.log_path).read_text(errors="replace")
    if json_out:
        tail = "\n".join(output.splitlines()[-OUTPUT_LINES:])
        emit_json({**asdict(record), "output": tail, "issue": issue, "secrets_missing": missing})
    else:
        console.print(output, end="", markup=False, highlight=False)
        style = "green" if record.status == "ok" else "red"
        console.print(f"[{style}]{record.status}[/{style}] {task} in {record.duration_s}s")
        console.print(f"log: {record.log_path}", markup=False)
        if issue:
            console.print(f"issue: {issue}", markup=False)
        if missing:
            names = ", ".join(missing)
            console.print(f"secrets missing: {names} (uvcron secrets set NAME)", markup=False)
    raise typer.Exit(0 if record.status == "ok" else 1)


def _missing_secrets(task: Task) -> list[str]:
    """Declared secrets in neither the environment nor the keychain. A real run refuses
    without them; a dry run goes ahead with the rest and names the missing ones."""
    found = keychain.lookup(task.secrets)
    return [n for n in task.secrets if n not in found]


def _interactive() -> bool:
    return sys.stdin.isatty()


def secrets_set(
    name: Annotated[str, typer.Argument(help="Secret name, as the task declares it")],
    json_out: Annotated[bool, typer.Option("--json", help="Compact JSON output.")] = False,
) -> None:
    """Save a secret's value in the macOS keychain for local runs. Asks for it, hidden."""
    with exit_on_error(json_out):
        if not SECRET_NAME.fullmatch(name):
            raise UvcronError(
                "invalid_secret_name",
                f"Secret name {name!r} is not valid.",
                "use capitals, digits and underscores, as declared in the task header",
            )
        if not _interactive():
            raise UvcronError(
                "stdin_not_tty",
                "uvcron secrets set asks for the value, so it needs a terminal.",
                f"a human runs it in their own terminal: uvcron secrets set {name}",
            )
        value = getpass.getpass(f"{name} (input hidden): ")
        if not value:
            raise UvcronError("empty_value", f"No value given for {name}.", "run it again")
        keychain.save(name, value)
    if json_out:
        emit_json({"secret": name, "status": "saved"})
    else:
        console.print(f"[green]saved[/green] {name} in the keychain")


def check(
    task: Annotated[
        str | None, typer.Argument(help="Task name. Omit to check every file in tasks/.")
    ] = None,
    json_out: Annotated[bool, typer.Option("--json", help="Compact JSON output.")] = False,
) -> None:
    """Validate task headers and list every problem. Exit 2 if any task is invalid."""
    with exit_on_error(json_out):
        paths = [find_task(task)] if task else all_tasks()
        results = check_tasks(paths, GhCli())
    ok = all(r.ok for r in results)
    if json_out:
        emit_json({"ok": ok, "tasks": [r.to_dict() for r in results]})
    else:
        for r in results:
            mark = "[green]ok[/green]" if r.ok else "[red]invalid[/red]"
            console.print(f"{mark} {escape(r.task)}")
            for e in r.errors:
                print_problem("error", "red", e)
            for w in r.warnings:
                print_problem("warning", "yellow", w)
            for name, where in r.secrets.items():
                console.print(f"  secret {name}: {', '.join(where) or 'missing'}", markup=False)
    raise typer.Exit(0 if ok else 2)


def deploy(
    task: Annotated[str, typer.Argument(help="Task name: deploys tasks/<task>.py")],
    json_out: Annotated[bool, typer.Option("--json", help="Compact JSON output.")] = False,
) -> None:
    """Schedule a task on its target, once its header is valid and its secrets exist."""
    with exit_on_error(json_out):
        path = find_task(task)
        result = deploy_task(path, _backends())

    if json_out:
        emit_json(result.to_dict())
    else:
        console.print(f"[green]{result.file}[/green] {result.path}", highlight=False)
        if result.secrets_uploaded:
            names = ", ".join(result.secrets_uploaded)
            console.print(f"uploaded from the keychain to {result.scheduler}: {names}")
        for w in result.warnings:
            print_problem("warning", "yellow", w)
        if result.active:
            console.print(f"active: {result.scheduler} runs this task on its schedule")
            zone = load_task(path).timezone
            if when := _next_run_cell(result.next_run, result.target, zone):
                console.print(f"next run: {when}")
        elif result.next:
            print_problem("next", "yellow", result.next, indent="")
    raise typer.Exit(0)


def trigger(
    task: Annotated[str, typer.Argument(help="Task name or file")],
    wait: Annotated[
        bool, typer.Option("--wait", help="Follow the run to its end; exit 1 unless ok.")
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="On GitHub, run with UVCRON_DRY_RUN=1: the real runner and secrets, no writes.",
        ),
    ] = False,
    json_out: Annotated[bool, typer.Option("--json", help="Compact JSON output.")] = False,
) -> None:
    """Start a run of a deployed task now, outside its schedule."""
    with exit_on_error(json_out):
        loaded = load_task(find_task(task))
        backend = _backends()[loaded.target]
        run_obj = trigger_task(loaded, backend, wait, dry_run)
        url = backend.runs_url(loaded)

    if json_out:
        run_dict = run_obj.to_dict() if run_obj else None
        emit_json({"task": loaded.name, "started": True, "runs_url": url, "run": run_dict})
    elif not wait:
        where = url or f"follow it with `uvcron logs {loaded.name}`"
        console.print(f"[green]started[/green] {loaded.name}: {escape(where)}")
    elif run_obj is None:
        where = f"; see {url}" if url else ""
        console.print(f"[yellow]started[/yellow] {loaded.name}, but no run showed up{where}")
    else:
        style = {"ok": "green"}.get(run_obj.status, "red")
        link = run_obj.url or run_obj.log_path
        console.print(f"[{style}]{run_obj.status}[/{style}] run {run_obj.id} {link}")
    raise typer.Exit(1 if wait and (run_obj is None or run_obj.status != "ok") else 0)


def status(
    json_out: Annotated[bool, typer.Option("--json", help="Compact JSON output.")] = False,
) -> None:
    """Every task's schedule, runs and deploy state, plus schedules left without a task.

    Exit 2 if a task is invalid or a schedule is orphaned, 1 if a last run failed.
    """
    with exit_on_error(json_out):
        rows = statuses(all_tasks(), _backends())

    invalid = any("error" in r for r in rows)
    failed = any((r.get("last_run") or {}).get("status") in FAILED for r in rows)
    if json_out:
        emit_json({"ok": not (invalid or failed), "tasks": rows})
    else:
        table = Table("Task", "Target", "Schedule", "Last run", "Next run", "Deploy", box=None)
        for r in rows:
            if "error" in r:
                code = r["error"]["error"]
                label = "orphan" if code == "orphan_schedule" else "invalid"
                table.add_row(r["task"], r.get("target", ""), "", f"[red]{label}[/red] {code}")
                continue
            sched = r["schedule"] or ""
            if sched and r["timezone"]:
                sched += f" {r['timezone']}"
            table.add_row(
                r["task"],
                r["target"],
                sched,
                _last_run_cell(r["last_run"]),
                _next_run_cell(r["next_run"], r["target"], r["timezone"]),
                _deploy_cell(r["deployed"]),
            )
        console.print(table)
        for r in rows:
            if "error" in r and r["error"]["error"] == "orphan_schedule":
                console.print(
                    f"orphan {r['task']}: remove it with: {r['error']['fix']}", markup=False
                )
        if any("error" in r and r["error"]["error"] != "orphan_schedule" for r in rows):
            console.print("run `uvcron check` for the invalid tasks", markup=False)
    raise typer.Exit(2 if invalid else 1 if failed else 0)


def _last_run_cell(run: dict | None) -> str:
    if not run:
        return "[dim]never[/dim]"
    style = {"ok": "green", "failed": "red", "timeout": "red"}.get(run["status"], "yellow")
    when = run["started_at"].replace("T", " ")[:16]
    link = f" [link={run['url']}]view[/link]" if run.get("url") else ""
    return f"[{style}]{run['status']}[/{style}] {when}{link}"


def _next_run_cell(next_run: str | None, target: str, timezone: str | None) -> str:
    """In the task's zone, or this machine's. GitHub may start late, hence the ~."""
    if not next_run:
        return ""
    when = datetime.fromisoformat(next_run).astimezone(ZoneInfo(timezone) if timezone else None)
    return ("~" if target == "github" else "") + when.strftime("%a %d %b %H:%M")


def _deploy_cell(state: str) -> str:
    return {
        "deployed": "[green]deployed[/green]",
        "changed": "[yellow]changed, run deploy[/yellow]",
        "not_deployed": "[yellow]not deployed[/yellow]",
    }[state]


def logs(
    task: Annotated[str, typer.Argument(help="Task name")],
    failed: Annotated[
        bool, typer.Option("--failed", help="The latest failed run, failed steps only.")
    ] = False,
    run_id: Annotated[str | None, typer.Option("--run", help="A specific run id.")] = None,
    lines: Annotated[int, typer.Option(help="Last N lines of the log; 0 for all.")] = 200,
    json_out: Annotated[bool, typer.Option("--json", help="Compact JSON output.")] = False,
) -> None:
    """Show the log of a task's latest run (or latest failed run, or a given run)."""
    with exit_on_error(json_out):
        loaded = load_task(find_task(task))
        backend = _backends()[loaded.target]
        run_obj = pick_run(loaded, backend, run_id, failed)
        text = backend.run_log(loaded, run_obj, failed_only=failed)

    all_lines = text.splitlines()
    shown = all_lines[-lines:] if lines > 0 else all_lines
    if json_out:
        emit_json(
            {
                "task": loaded.name,
                "run": run_obj.to_dict(),
                "truncated": len(shown) < len(all_lines),
                "log": "\n".join(shown),
            }
        )
    else:
        console.print("\n".join(shown), markup=False, highlight=False)
        if len(shown) < len(all_lines):
            console.print(
                f"(last {len(shown)} of {len(all_lines)} lines; --lines 0 for all)", markup=False
            )
        console.print(
            f"{run_obj.status} run {run_obj.id} {run_obj.url or run_obj.log_path}", markup=False
        )
    raise typer.Exit(0)
