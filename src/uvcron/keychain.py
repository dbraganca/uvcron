"""Secrets, kept in the macOS login keychain: read by local runs, uploaded by deploy.

Each secret is a generic password with service `uvcron` and the secret's name as account,
so one value serves every task and repo that declares that name. uvcron goes through the
`security` CLI rather than a Python binding: the keychain trusts the program that created
an item, and /usr/bin/security never changes, so a launchd run reads it without an
"allow access?" dialog that nobody is there to click.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterable

from uvcron.errors import UvcronError

SERVICE = "uvcron"
_NOT_FOUND = 44  # exit code of `security find-generic-password` for a missing item


def _security(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess:
    """Run `security`. Off macOS nothing is stored: reads find nothing, saves fail."""
    if sys.platform != "darwin":
        if args[0] == "find-generic-password":
            return subprocess.CompletedProcess(args, _NOT_FOUND, "", "")
        raise UvcronError(
            "keychain_unavailable",
            "The local secret store is the macOS keychain, and this isn't macOS.",
            "export the secret in the environment that runs the task",
        )
    # A new session has no terminal, so `security` reads a value from stdin rather than
    # asking the user for it again.
    return subprocess.run(
        ["security", *args],
        input=stdin,
        capture_output=True,
        text=True,
        start_new_session=True,
    )


def read(name: str) -> str | None:
    """The stored value, or None if there is none."""
    out = _security(["find-generic-password", "-s", SERVICE, "-a", name, "-w"])
    if out.returncode == _NOT_FOUND:
        return None
    if out.returncode:
        raise UvcronError(
            "keychain_failed",
            f"Reading {name} from the keychain failed (security exit {out.returncode}).",
            "unlock the login keychain (`security unlock-keychain`), then try again",
        )
    return out.stdout.removesuffix("\n")


def save(name: str, value: str) -> None:
    """Store or replace a value. It goes to `security` on stdin, never on a command line."""
    out = _security(
        ["add-generic-password", "-U", "-s", SERVICE, "-a", name, "-w"], f"{value}\n{value}\n"
    )
    if out.returncode:
        raise UvcronError(
            "keychain_failed",
            f"Saving {name} to the keychain failed (security exit {out.returncode}).",
            "unlock the login keychain (`security unlock-keychain`), then try again",
        )


def lookup(names: Iterable[str]) -> dict[str, str]:
    """Values for the given names that exist: the environment first, then the keychain."""
    found = {}
    for name in names:
        value = os.environ.get(name) or read(name)
        if value:
            found[name] = value
    return found


def missing_error(task_name: str, missing: list[str], secrets: dict) -> UvcronError:
    """`secrets_missing` for a local run or deploy: names and help only, never values."""
    described = []
    for name in missing:
        spec = secrets.get(name) or {}
        extra = "; ".join(v for v in (spec.get("help"), spec.get("get")) if v)
        described.append(f"{name} ({extra})" if extra else name)
    commands = "; ".join(f"uvcron secrets set {n}" for n in missing)
    return UvcronError(
        "secrets_missing",
        f"{task_name} declares secrets the keychain doesn't have: {', '.join(described)}.",
        f"a human runs, in their own terminal (it asks for the value): {commands}",
    )
