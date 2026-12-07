# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx", "anthropic"]
#
# [tool.uvcron]
# schedule = "0 7 * * *"
# timezone = "Europe/Lisbon"
# target = "github"
# timeout = 10
# on_failure = { issue = true }
#
# [tool.uvcron.secrets]
# GH_TOKEN = { help = "Fine-grained token for this repo, Issues: read and write", get = "https://github.com/settings/personal-access-tokens/new" }
# ANTHROPIC_API_KEY = { help = "Anthropic API key", get = "https://console.anthropic.com/settings/keys", pattern = "^sk-ant-" }
# ///
"""Every morning, label new issues as bug, enhancement or question.

A hybrid: code picks the issues and applies the labels; one model call per issue only
classifies it, as structured output. The label is the record of what was done, so a late
or repeated run never labels twice, and a day with no new issues makes no model call.
"""

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import anthropic
import httpx

LABELS = ["bug", "enhancement", "question"]
LOOKBACK = timedelta(hours=26)  # a little over a day, so a late run misses nothing
MAX_PER_RUN = 50
MODEL = "claude-haiku-5-5"
DRY_RUN = bool(os.environ.get("UVCRON_DRY_RUN"))
API = "https://api.github.com"


def repo() -> str:
    if name := os.environ.get("GITHUB_REPOSITORY"):
        return name
    url = subprocess.check_output(["git", "remote", "get-url", "origin"], text=True).strip()
    return url.removesuffix(".git").split("github.com")[-1].lstrip(":/")


def gh() -> httpx.Client:
    return httpx.Client(base_url=API, headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}"})


def fetch(client: httpx.Client, name: str) -> list[dict]:
    """Open issues opened since LOOKBACK that have none of LABELS yet."""
    since = (datetime.now(UTC) - LOOKBACK).isoformat()
    issues, page = [], 1
    while True:
        r = client.get(
            f"/repos/{name}/issues",
            params={"state": "open", "since": since, "per_page": 100, "page": page},
        )
        r.raise_for_status()
        batch = r.json()
        issues += [
            i
            for i in batch
            if "pull_request" not in i
            and i["created_at"] >= since
            and not {lab["name"] for lab in i["labels"]} & set(LABELS)
        ]
        if len(batch) < 100:
            return issues
        page += 1


def classify(model: anthropic.Anthropic, issue: dict) -> str:
    """One model call; the answer is forced into the schema, never parsed from prose."""
    reply = model.messages.create(
        model=MODEL,
        max_tokens=200,
        tools=[
            {
                "name": "label",
                "description": "The single label that fits this GitHub issue.",
                "input_schema": {
                    "type": "object",
                    "properties": {"label": {"type": "string", "enum": LABELS}},
                    "required": ["label"],
                },
            }
        ],
        tool_choice={"type": "tool", "name": "label"},
        messages=[
            {
                "role": "user",
                "content": f"Title: {issue['title']}\n\n{(issue.get('body') or '')[:4000]}",
            }
        ],
    )
    return next(b.input["label"] for b in reply.content if b.type == "tool_use")


def main() -> None:
    name = repo()
    with gh() as client:
        issues = fetch(client, name)
        if not issues:
            print("no new issues")
            return  # no model call on a quiet day
        todo, left = issues[:MAX_PER_RUN], len(issues[MAX_PER_RUN:])
        model, failed = anthropic.Anthropic(), 0
        for issue in todo:
            try:
                label = classify(model, issue)
                print(f"#{issue['number']} {issue['title']}: {label}")
                if not DRY_RUN:
                    client.post(
                        f"/repos/{name}/issues/{issue['number']}/labels",
                        json={"labels": [label]},
                    ).raise_for_status()
            except Exception as e:  # label the rest, then fail the run
                failed += 1
                print(f"#{issue['number']}: {e}", file=sys.stderr)
        if left:
            print(f"{left} more issues left for the next run (cap {MAX_PER_RUN})")
        if failed:
            sys.exit(f"{failed} of {len(todo)} issues could not be labelled")


if __name__ == "__main__":
    main()
