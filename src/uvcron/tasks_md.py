"""TASKS.md: the repo's scheduled tasks, readable by teammates who don't have uvcron.

Regenerated on every deploy from the task headers. It says what is meant to run, not
whether it ran; `uvcron status` answers that.
"""

from __future__ import annotations

import ast
from collections.abc import Mapping
from pathlib import Path

from uvcron.backends.base import GENERATED_MARK, Backend
from uvcron.errors import UvcronError
from uvcron.task import load_task

PATH = Path("TASKS.md")
_TARGETS = {"github": "GitHub Actions", "local": "launchd on one Mac"}


def render(paths: list[Path], backends: Mapping[str, Backend]) -> str:
    lines = [
        f"<!-- {GENERATED_MARK} from tasks/*.py on each `uvcron deploy`;"
        " edits here are overwritten. -->",
        "# Scheduled tasks",
        "",
        "Each task is a script in `tasks/`; its header says when and where it runs.",
        "",
        "| Task | What it does | Schedule | Runs on | Runs |",
        "| --- | --- | --- | --- | --- |",
    ]
    for path in paths:
        link = f"[{path.stem}](tasks/{path.name})"
        try:
            task = load_task(path)
        except UvcronError as e:
            lines.append(f"| {link} | header invalid: `{e.code}` | | | |")
            continue
        schedule = task.uvcron.get("schedule")
        when = f"`{schedule}` {task.uvcron.get('timezone') or ''}".strip() if schedule else ""
        target = task.uvcron.get("target", "local")
        try:
            url = backends[target].runs_url(task) if target in backends else None
        except UvcronError:
            url = None  # e.g. no GitHub remote yet
        runs = f"[runs]({url})" if url else "`uvcron status`"
        row = [link, _summary(path), when, _TARGETS.get(target, target), runs]
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines) + "\n"


def _summary(path: Path) -> str:
    """First line of the task's docstring."""
    try:
        doc = ast.get_docstring(ast.parse(path.read_text())) or ""
    except SyntaxError:
        return ""
    return doc.strip().split("\n", 1)[0].replace("|", "\\|")
