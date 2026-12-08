import json
import subprocess

import pytest

from uvcron.backends.github import gh as gh_module
from uvcron.backends.github.gh import GhCli
from uvcron.errors import UvcronError


@pytest.fixture
def gh_answers(monkeypatch):
    """Stands in for the `gh` binary: (returncode, stdout, stderr) per call, in order."""
    answers = []
    monkeypatch.setattr(gh_module.shutil, "which", lambda name: "/bin/gh")
    monkeypatch.setattr(
        gh_module.subprocess,
        "run",
        lambda args, **kw: subprocess.CompletedProcess(args, *answers.pop(0)),
    )
    return answers


REPO = (0, json.dumps({"nameWithOwner": "me/repo", "defaultBranchRef": {"name": "main"}}), "")


def code(call) -> str:
    with pytest.raises(UvcronError) as e:
        call()
    return e.value.code


def test_not_found_is_an_error_with_a_fix(gh_answers):
    gh_answers += [REPO, (1, "", "HTTP 404: Not Found")]
    assert code(GhCli().secret_names) == "github_not_found"


def test_a_repo_with_no_commits(gh_answers):
    gh_answers.append((0, json.dumps({"nameWithOwner": "me/new", "defaultBranchRef": None}), ""))
    assert code(GhCli().repo) == "repo_empty"


def test_no_github_remote(gh_answers):
    gh_answers.append((1, "", "none of the git remotes configured point to a known GitHub host"))
    assert code(GhCli().repo) == "no_github_repo"
