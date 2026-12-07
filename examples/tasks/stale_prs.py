# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx"]
#
# [tool.uvcron]
# schedule = "0 9 * * 1-5"
# timezone = "Europe/Lisbon"
# target = "github"
# timeout = 5
# on_failure = { issue = true }
#
# [tool.uvcron.secrets]
# GH_TOKEN = { help = "Fine-grained token for this repo, Pull requests: read", get = "https://github.com/settings/personal-access-tokens/new" }
# SLACK_TOKEN = { help = "Slack bot token with chat:write, invited to the channel", get = "https://api.slack.com/apps", pattern = "^xoxb-" }
# ///
"""Weekday post to #eng of the open PRs that have waited more than 2 days for a first review.

A plain script: no model. Fetch, decide, act are separate functions, so `waiting()` can be
tested against a saved search result. Posts nothing when no PR is waiting.
"""

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import httpx

CHANNEL = "#eng"
WAIT = timedelta(days=2)
DRY_RUN = bool(os.environ.get("UVCRON_DRY_RUN"))


def repo() -> str:
    """owner/name: set on GitHub; locally, from the git remote."""
    if name := os.environ.get("GITHUB_REPOSITORY"):
        return name
    url = subprocess.check_output(["git", "remote", "get-url", "origin"], text=True).strip()
    return url.removesuffix(".git").split("github.com")[-1].lstrip(":/")


def fetch(name: str) -> list[dict]:
    """Every open, non-draft PR with no review yet, page by page."""
    headers = {"Authorization": f"Bearer {os.environ['GH_TOKEN']}"}
    query = f"repo:{name} is:pr is:open draft:false review:none"
    prs, page = [], 1
    while True:
        r = httpx.get(
            "https://api.github.com/search/issues",
            params={"q": query, "per_page": 100, "page": page},
            headers=headers,
        )
        if r.status_code == 403:
            needed = r.headers.get("X-Accepted-GitHub-Permissions", "unknown")
            sys.exit(f"GitHub refused the search (403); the token needs: {needed}")
        r.raise_for_status()
        items = r.json()["items"]
        prs += items
        if len(items) < 100:
            return prs
        page += 1


def waiting(prs: list[dict], now: datetime) -> list[str]:
    """The lines to post, oldest first. Pure: no network."""
    old = [p for p in prs if now - datetime.fromisoformat(p["created_at"]) > WAIT]
    old.sort(key=lambda p: p["created_at"])
    return [
        f"• <{p['html_url']}|{p['title']}> by {p['user']['login']}, "
        f"{(now - datetime.fromisoformat(p['created_at'])).days} days"
        for p in old
    ]


def post(lines: list[str]) -> None:
    text = f"*PRs waiting more than 2 days for review* ({len(lines)})\n" + "\n".join(lines)
    if DRY_RUN:
        print(f"would post to {CHANNEL}:\n{text}")
        return
    r = httpx.post(
        "https://slack.com/api/chat.postMessage",
        headers={"Authorization": f"Bearer {os.environ['SLACK_TOKEN']}"},
        json={"channel": CHANNEL, "text": text, "unfurl_links": False},
    )
    if not r.json().get("ok"):
        sys.exit(f"Slack refused the post: {r.json().get('error')}")


def main() -> None:
    lines = waiting(fetch(repo()), datetime.now(UTC))
    if not lines:
        print("no PR is waiting")
        return
    post(lines)


if __name__ == "__main__":
    main()
