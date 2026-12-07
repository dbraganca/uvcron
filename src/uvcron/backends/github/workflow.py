"""Render a task as a GitHub Actions workflow: .github/workflows/uvcron-<task>.yml."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from uvcron import issues
from uvcron.backends.base import GENERATED_MARK
from uvcron.schedule import to_utc
from uvcron.task import Task

CHECKOUT = "actions/checkout@v7.0.1"
SETUP_UV = "astral-sh/setup-uv@v10.3.3"
DEFAULT_TIMEOUT_MINUTES = 30
DRY_RUN_TITLE = "(dry run)"  # ends the title of a run started with `trigger --dry-run`


def workflow_path(task: Task) -> str:
    return f".github/workflows/uvcron-{task.name}.yml"


def render(task: Task, year: int | None = None) -> str:
    """The workflow file for a task. `year` fixes the DST lookup in tests."""
    name = task.name
    script = f"tasks/{name}.py"
    timeout = math.ceil(task.timeout_minutes or DEFAULT_TIMEOUT_MINUTES)
    lines = [
        f"# {GENERATED_MARK} from {script}. To change it, edit the task's header and run",
        f"# `uvcron deploy {name}`; edits made here are overwritten on the next deploy.",
        f"# Without uvcron, this workflow is equivalent to: uv run {script}"
        + (", after the setup steps below." if task.setup else ""),
        f"name: uvcron-{name}",
        "run-name: ${{ inputs.dry_run && "
        f"'uvcron-{name} {DRY_RUN_TITLE}' || 'uvcron-{name}' }}}}",
        "",
        "on:",
    ]
    schedule = task.uvcron.get("schedule")
    if schedule:
        lines.append("  schedule:")
        lines += [
            f"    {c}" for c in _schedule_comment(schedule, task.uvcron.get("timezone"), year)
        ]
        offset = standard_offset(task.uvcron.get("timezone"), year)
        lines += [f'    - cron: "{c}"' for c in to_utc(schedule, offset)]
    lines += [
        "  workflow_dispatch:",
        "    inputs:",
        "      dry_run:",
        "        description: Read everything, write nothing (sets UVCRON_DRY_RUN=1)",
        "        type: boolean",
        "        default: false",
        "",
        "# One run at a time for this task.",
        "concurrency:",
        f"  group: uvcron-{name}",
        "  cancel-in-progress: false",
        "",
        "permissions:",
        "  contents: read",
        *(["  issues: write", "  actions: read"] if task.issue_on_failure else []),
        "",
        "jobs:",
        "  run:",
        "    runs-on: ubuntu-latest",
        "    steps:",
        f"      - uses: {CHECKOUT}",
        "",
        f"      - uses: {SETUP_UV}",
        "",
    ]
    if task.setup:
        lines.append("      # From the task's setup lines; uvcron runs these only on GitHub.")
    for cmd in task.setup:
        lines += ["      - run: |", *[f"          {c}" for c in cmd.splitlines()], ""]
    lines += [
        f"      - name: Run {name}",
        # UVCRON_DRY_RUN is set only for a dry run, and absent otherwise, as locally.
        f"        run: ${{{{ inputs.dry_run && 'UVCRON_DRY_RUN=1 ' || '' }}}}uv run {script}",
        # On the step, not the job, so a timeout still reaches the issue steps below.
        f"        timeout-minutes: {timeout}",
    ]
    secrets = task.uvcron.get("secrets") or {}
    if secrets:
        lines.append("        env:")
        lines += [f"          {s}: ${{{{ secrets.{s} }}}}" for s in secrets]
    if task.issue_on_failure:
        lines += _issue_steps(name)
    return "\n".join(lines) + "\n"


_RUN_URL = "${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}"
_FIND_ISSUE = (
    "n=$(gh issue list --state open --limit 500 --json number,title"
    " --jq '.[] | select(.title == env.TITLE) | .number' | head -n 1)"
)


def _issue_steps(name: str) -> list[str]:
    """on_failure = { issue = true }, in shell: the same as uvcron.issues.report."""
    env = [
        "        env:",
        "          GH_TOKEN: ${{ github.token }}",
        "          GH_REPO: ${{ github.repository }}",
        f'          TITLE: "{issues.title(name)}"',
        f"          RUN: {_RUN_URL}",
    ]
    return [
        "",
        "      # on_failure = { issue = true }: one open issue per failing task, a comment on",
        "      # each further failure, closed by the next successful run.",
        "      - name: Open or comment on the failure issue",
        "        if: failure() && !inputs.dry_run",
        *env,
        "          BODY: |",
        *[f"            {line}" if line else "" for line in issues.body(name).splitlines()],
        "        run: |",
        "          # What changed since the last successful run (uvcron.issues.changes);",
        "          # left out if the lookup fails, so it never stops the issue.",
        '          changes=""',
        f"          if good=$(gh run list --workflow uvcron-{name}.yml --status success"
        " --limit 1 --json headSha --jq '.[0].headSha // \"\"'); then",
        '            if [ -z "$good" ]; then',
        f'              changes="{issues.NO_GOOD_RUN}"',
        '            elif [ "$good" = "$GITHUB_SHA" ]; then',
        f'              changes="{issues.SAME_CODE}"',
        "            else",
        '              changes="Changes since the last successful run: '
        '$GITHUB_SERVER_URL/$GITHUB_REPOSITORY/compare/$good...$GITHUB_SHA"',
        "            fi",
        "          fi",
        f"          {_FIND_ISSUE}",
        '          if [ -n "$n" ]; then',
        '            gh issue comment "$n" --body "failed again: $RUN',
        "",
        '          $changes"',
        "          else",
        '            gh issue create --title "$TITLE" --body "${BODY}',
        "          failed: $RUN",
        "",
        '          $changes"',
        "          fi",
        "",
        "      - name: Close the failure issue",
        "        if: success() && !inputs.dry_run",
        *env,
        "        run: |",
        f"          {_FIND_ISSUE}",
        '          if [ -n "$n" ]; then',
        '            gh issue close "$n" --comment "Recovered: a run succeeded. $RUN"',
        "          fi",
    ]


def _offsets(timezone: str | None, year: int | None) -> tuple[int, int]:
    """(standard, daylight) UTC offsets in minutes; equal when the zone has no DST."""
    if not timezone or timezone == "UTC":
        return 0, 0
    zone = ZoneInfo(timezone)
    y = year or datetime.now(UTC).year
    samples = [
        datetime(y, m, 15, 12, tzinfo=zone).utcoffset().total_seconds() // 60 for m in (1, 7)
    ]
    return int(min(samples)), int(max(samples))


def standard_offset(timezone: str | None, year: int | None) -> int:
    return _offsets(timezone, year)[0]


def _schedule_comment(schedule: str, timezone: str | None, year: int | None) -> list[str]:
    if not timezone or timezone == "UTC":
        return ["# GitHub cron is UTC."]
    standard, daylight = _offsets(timezone, year)
    head = f'# Task schedule "{schedule}" in {timezone}. GitHub cron is UTC;'
    if standard == daylight:
        return [head, f"# {timezone} is always {_fmt(standard)}."]
    late = _fmt_hours(daylight - standard)
    return [
        head,
        f"# these lines use standard time ({_fmt(standard)}), so during daylight saving time",
        f"# ({_fmt(daylight)}) runs happen {late} later in local time.",
    ]


def _fmt(offset: int) -> str:
    sign = "+" if offset >= 0 else "-"
    h, m = divmod(abs(offset), 60)
    return f"UTC{sign}{h}" + (f":{m:02d}" if m else "")


def _fmt_hours(minutes: int) -> str:
    if minutes == 60:
        return "one hour"
    return f"{minutes // 60} hours" if minutes % 60 == 0 else f"{minutes} minutes"
