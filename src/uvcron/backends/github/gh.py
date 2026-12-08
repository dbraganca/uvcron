"""The GitHub interface uvcron needs, and its implementation on the `gh` CLI.

Tests use a fake with the same methods, so unit tests never touch the network.
Nothing here reads or returns a secret value: `gh secret list` gives names only, and
`set_secret` hands the value to `gh` on stdin, never on a command line.
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any, Protocol

from uvcron.errors import UvcronError


@dataclass(frozen=True)
class Repo:
    name: str  # owner/name
    default_branch: str


@dataclass(frozen=True)
class GhRun:
    id: str
    status: str  # queued | in_progress | completed
    conclusion: str | None  # success | failure | cancelled | timed_out | ... when completed
    created_at: str
    event: str
    url: str
    title: str = ""


class GitHub(Protocol):
    def repo(self) -> Repo: ...

    def secret_names(self) -> set[str]: ...

    def set_secret(self, name: str, value: str) -> None: ...

    def file_on_branch(self, path: str, branch: str) -> str | None:
        """The file's text on that branch, or None if it isn't there."""

    def list_dir(self, path: str, branch: str) -> list[str]:
        """File names in a directory on that branch; empty if it isn't there."""

    def list_runs(self, workflow: str, limit: int) -> list[GhRun]:
        """Newest first; empty if the workflow doesn't exist on GitHub."""

    def run_log(self, run_id: str, failed_only: bool) -> str: ...

    def run_workflow(self, workflow: str, branch: str, dry_run: bool) -> None: ...

    def open_issue(self, title: str) -> int | None:
        """The number of the open issue with exactly this title, if there is one."""

    def create_issue(self, title: str, body: str) -> int: ...

    def comment_issue(self, number: int, body: str) -> None: ...

    def close_issue(self, number: int, comment: str) -> None: ...


class GhCli:
    """GitHub through the `gh` CLI, for the repo in the current directory."""

    def __init__(self) -> None:
        self._repo: Repo | None = None

    def repo(self) -> Repo:
        if self._repo is None:
            data = json.loads(self._gh("repo", "view", "--json", "nameWithOwner,defaultBranchRef"))
            if not data["defaultBranchRef"]:
                raise UvcronError(
                    "repo_empty",
                    f"{data['nameWithOwner']} has no commits yet.",
                    "push a first commit to GitHub",
                )
            self._repo = Repo(data["nameWithOwner"], data["defaultBranchRef"]["name"])
        return self._repo

    def secret_names(self) -> set[str]:
        out = self._gh("secret", "list", "--repo", self.repo().name, "--json", "name")
        return {s["name"] for s in json.loads(out)}

    def set_secret(self, name: str, value: str) -> None:
        self._gh("secret", "set", name, "--repo", self.repo().name, stdin=value)

    def file_on_branch(self, path: str, branch: str) -> str | None:
        found = self._contents(path, branch)
        return None if found is None else base64.b64decode(found["content"]).decode()

    def list_dir(self, path: str, branch: str) -> list[str]:
        entries = self._contents(path, branch) or []
        return [e["name"] for e in entries if e.get("type") == "file"]

    def _contents(self, path: str, branch: str) -> Any:
        """The contents API's answer for a path on a branch; None if it isn't there."""
        try:
            return json.loads(
                self._gh("api", f"repos/{self.repo().name}/contents/{path}?ref={branch}")
            )
        except _NotFound:
            return None

    def list_runs(self, workflow: str, limit: int) -> list[GhRun]:
        fields = "databaseId,status,conclusion,createdAt,event,url,displayTitle"
        args = ["run", "list", "--repo", self.repo().name, "--workflow", workflow]
        try:
            out = self._gh(*args, "--limit", str(limit), "--json", fields)
        except _NotFound:
            return []
        return [
            GhRun(
                str(r["databaseId"]),
                r["status"],
                r.get("conclusion") or None,
                r["createdAt"],
                r["event"],
                r["url"],
                r.get("displayTitle") or "",
            )
            for r in json.loads(out)
        ]

    def run_log(self, run_id: str, failed_only: bool) -> str:
        flag = "--log-failed" if failed_only else "--log"
        return self._gh("run", "view", run_id, "--repo", self.repo().name, flag)

    def run_workflow(self, workflow: str, branch: str, dry_run: bool) -> None:
        args = ["workflow", "run", workflow, "--repo", self.repo().name, "--ref", branch]
        self._gh(*args, *(["-f", "dry_run=true"] if dry_run else []))

    def open_issue(self, title: str) -> int | None:
        args = ["issue", "list", "--repo", self.repo().name, "--state", "open", "--limit", "500"]
        issues = json.loads(self._gh(*args, "--json", "number,title"))
        return next((i["number"] for i in issues if i["title"] == title), None)

    def create_issue(self, title: str, body: str) -> int:
        repo = self.repo().name
        url = self._gh("issue", "create", "--repo", repo, "--title", title, "--body", body)
        return int(url.strip().rsplit("/", 1)[1])

    def comment_issue(self, number: int, body: str) -> None:
        self._gh("issue", "comment", str(number), "--repo", self.repo().name, "--body", body)

    def close_issue(self, number: int, comment: str) -> None:
        repo = self.repo().name
        self._gh("issue", "close", str(number), "--repo", repo, "--comment", comment)

    def _gh(self, *args: str, stdin: str | None = None) -> str:
        if shutil.which("gh") is None:
            raise UvcronError(
                "gh_not_found",
                "The GitHub CLI `gh` is not installed.",
                "install it (https://cli.github.com) and run `gh auth login`",
            )
        proc = subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True)
        if proc.returncode == 0:
            return proc.stdout
        err = proc.stderr.strip()
        command = f"`gh {args[0]} {args[1]}`"
        if "HTTP 404" in err or "Not Found" in err or "could not find any workflows" in err:
            raise _NotFound(command, err)
        if "gh auth login" in err or "not logged" in err:
            raise UvcronError(
                "gh_not_authenticated", "`gh` is not logged in.", "run `gh auth login`"
            )
        if "git remote" in err.lower() or "not a git repository" in err.lower():
            raise UvcronError(
                "no_github_repo",
                "This directory is not a git repo with a GitHub remote.",
                "run from the repo root, and add a GitHub remote (`gh repo create` or "
                "`git remote add origin ...`)",
            )
        raise UvcronError(
            "gh_failed",
            f"{command} failed: {err}",
            "check `gh auth status`, then run the same `gh` command by hand to see more",
        )


class _NotFound(UvcronError):
    def __init__(self, command: str, err: str) -> None:
        super().__init__(
            "github_not_found",
            f"{command} found nothing: {err}",
            "check that it exists on GitHub (a new workflow must be on the default branch) "
            "and that `gh auth status` has access to the repo",
        )
