"""Parse the PEP 723 header of a task file and validate its [tool.uvcron] table."""

from __future__ import annotations

import ast
import difflib
import re
import tomllib
import zoneinfo
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from uvcron.errors import UvcronError
from uvcron.schedule import standard_offset, to_utc, validate_cron

# Reference regex from PEP 723.
_BLOCK = re.compile(r"(?m)^# /// (?P<type>[a-zA-Z0-9-]+)$\s(?P<content>(^#(| .*)$\s)+)^# ///$")

_KNOWN_KEYS = ("schedule", "timezone", "target", "on_failure", "timeout", "secrets", "setup")
_SECRET_FIELDS = ("help", "get", "pattern")
SECRET_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")
# Env vars a task may read that are never secrets to declare.
_RUNTIME_ENV = frozenset({"HOME", "PATH", "USER", "PWD", "TZ", "LANG", "CI", "TMPDIR"})
# Name parts that suggest a secret. Other undeclared env vars are usually settings (a dry-run
# flag, say), and warning about those taught people to ignore the warning (ADR 0003).
_SECRET_WORDS = frozenset(
    "TOKEN KEY APIKEY SECRET PASSWORD PASSWD PASS PAT CREDENTIAL CREDENTIALS AUTH DSN "
    "WEBHOOK COOKIE SESSION PRIVATE DATABASE".split()
)
_TARGETS = ("local", "github")
TASKS_DIR = Path("tasks")

# Package managers whose install lines `check` expects to pin a version.
_INSTALLERS = {"npm", "pnpm", "yarn", "pip", "pip3", "uv"}


@dataclass(frozen=True)
class Task:
    name: str
    path: Path
    uvcron: dict[str, Any] = field(default_factory=dict)

    @property
    def target(self) -> str:
        return self.uvcron.get("target", "local")

    @property
    def schedule(self) -> str | None:
        return self.uvcron.get("schedule")

    @property
    def timezone(self) -> str | None:
        return self.uvcron.get("timezone")

    @property
    def secrets(self) -> dict[str, dict[str, str]]:
        return self.uvcron.get("secrets", {})

    @property
    def timeout_minutes(self) -> float:
        return self.uvcron.get("timeout", 30)

    @property
    def setup(self) -> list[str]:
        return list(self.uvcron.get("setup", []))

    @property
    def issue_on_failure(self) -> bool:
        return self.uvcron.get("on_failure", {}).get("issue", False)


@dataclass(frozen=True)
class CheckResult:
    task: str
    errors: list[UvcronError] = field(default_factory=list)
    warnings: list[UvcronError] = field(default_factory=list)
    # Secret name -> where it is kept: "keychain", "github".
    secrets: dict[str, list[str]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "ok": self.ok,
            "errors": [e.to_dict() for e in self.errors],
            "warnings": [
                {"warning": w.code, "message": w.message, "fix": w.fix} for w in self.warnings
            ],
            "secrets": self.secrets,
        }


def find_task(name: str, tasks_dir: Path = TASKS_DIR) -> Path:
    """`name` is a task name or its file, so `x` and `tasks/x.py` both work."""
    path = tasks_dir / f"{Path(name).name.removesuffix('.py')}.py"
    if not path.is_file():
        raise UvcronError(
            "task_not_found",
            f"No task file at {path}.",
            f"create {path}, or run from the repo root that contains tasks/",
        )
    return path


def all_tasks() -> list[Path]:
    paths = sorted(TASKS_DIR.glob("*.py"))
    if not paths:
        raise UvcronError(
            "no_tasks",
            f"No task files in {TASKS_DIR}/.",
            "run from the repo root that contains tasks/, or create tasks/<name>.py",
        )
    return paths


def load_task(path: Path) -> Task:
    """Parse and validate a task; raise the first problem found."""
    config, _ = _parse(path)
    errors = _validate(config)
    if errors:
        raise errors[0]
    return Task(name=path.stem, path=path, uvcron=config)


def check_task(path: Path) -> CheckResult:
    """Report every problem in a task, plus warnings for undeclared env reads."""
    try:
        config, text = _parse(path)
    except UvcronError as e:
        return CheckResult(path.stem, errors=[e])
    errors = _validate(config)
    warnings: list[UvcronError] = []
    try:
        reads = literal_env_reads(text)
    except SyntaxError as e:
        errors.append(
            UvcronError(
                "task_syntax_error",
                f"{path} line {e.lineno}: {e.msg}.",
                "fix the Python syntax",
            )
        )
    else:
        warnings += _env_warnings(config, reads)
    setup = config.get("setup")
    if isinstance(setup, list):
        warnings += [_unpinned_warning(cmd, names) for cmd in setup if (names := _unpinned(cmd))]
    return CheckResult(path.stem, errors=errors, warnings=warnings)


def _env_warnings(config: dict[str, Any], reads: set[str]) -> list[UvcronError]:
    warnings: list[UvcronError] = []
    secrets = config.get("secrets")
    declared = set(secrets) if isinstance(secrets, dict) else set()
    for name in sorted(reads - declared - _RUNTIME_ENV):
        if name.startswith(("GITHUB_", "RUNNER_")) or not looks_secret(name):
            continue
        warnings.append(
            UvcronError(
                "env_not_declared",
                f"The task reads {name}, which looks like a secret, but "
                "[tool.uvcron.secrets] does not declare it.",
                f"add '# {name} = {{ help = \"...\" }}' under '# [tool.uvcron.secrets]',"
                " or ignore this if it is not a secret",
            )
        )
    return warnings


def looks_secret(name: str) -> bool:
    """API_KEY, SLACK_TOKEN, DATABASE_URL: yes. DRY_RUN, LOG_LEVEL: no."""
    return any(part in _SECRET_WORDS for part in name.upper().split("_"))


def _unpinned(cmd: Any) -> list[str]:
    """Packages an install line names without a version, e.g. 'npm install -g foo'."""
    if not isinstance(cmd, str):
        return []
    words = cmd.split()
    for i, word in enumerate(words[:-1]):
        if word in _INSTALLERS and words[i + 1] in ("install", "add"):
            break
        if word == "uv" and words[i + 1 : i + 3] == ["tool", "install"]:
            break
    else:
        return []
    packages: list[str] = []
    for w in words[i + 2 :]:
        if w in ("&&", "||", ";", "|"):
            break
        if not w.startswith("-") and w != "install":
            packages.append(w)
    return [p for p in packages if not re.search(r"(.@\d|==)", p)]


def _unpinned_warning(cmd: str, names: list[str]) -> UvcronError:
    return UvcronError(
        "setup_unpinned",
        f"setup line {cmd!r} installs {', '.join(names)} without a version, "
        "so runs can change silently.",
        "pin a version, e.g. 'npm install -g some-cli@1.2.3' or 'pip install pkg==1.2.3'",
    )


def literal_env_reads(source: str) -> set[str]:
    """Names read with a literal os.environ[...], os.environ.get(...) or os.getenv(...)."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Subscript) and _is_environ(node.value):
            key = node.slice
        elif isinstance(node, ast.Call) and node.args and _is_env_getter(node.func):
            key = node.args[0]
        else:
            continue
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            names.add(key.value)
    return names


def _is_environ(node: ast.expr) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "environ") or (
        isinstance(node, ast.Name) and node.id == "environ"
    )


def _is_env_getter(func: ast.expr) -> bool:
    if isinstance(func, ast.Name):
        return func.id == "getenv"
    if isinstance(func, ast.Attribute):
        if func.attr == "getenv":
            return True
        return func.attr in ("get", "pop", "setdefault") and _is_environ(func.value)
    return False


def _parse(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text()
    matches = [m for m in _BLOCK.finditer(text) if m.group("type") == "script"]
    if not matches:
        raise UvcronError(
            "header_missing",
            f"{path} has no PEP 723 '# /// script' header.",
            "add a '# /// script' ... '# ///' block with a [tool.uvcron] table",
        )
    if len(matches) > 1:
        raise UvcronError(
            "header_duplicate",
            f"{path} has more than one '# /// script' block.",
            "keep a single '# /// script' block",
        )
    body = "".join(
        line[2:] if line.startswith("# ") else line[1:]
        for line in matches[0].group("content").splitlines(keepends=True)
    )
    try:
        data = tomllib.loads(body)
    except tomllib.TOMLDecodeError as e:
        raise UvcronError(
            "header_invalid_toml",
            f"The script header in {path} is not valid TOML: {e}",
            "fix the TOML syntax inside the '# /// script' block",
        ) from e

    tool = data.get("tool", {})
    config = tool.get("uvcron") if isinstance(tool, dict) else None
    if config is None:
        raise UvcronError(
            "uvcron_table_missing",
            f"The script header in {path} has no [tool.uvcron] table.",
            "add '# [tool.uvcron]' to the header, e.g. '# schedule = \"0 9 * * 1\"'",
        )
    if not isinstance(config, dict):
        raise UvcronError(
            "invalid_value",
            "tool.uvcron must be a table.",
            "write it as '# [tool.uvcron]' followed by key = value lines",
        )
    return config, text


def _validate(config: dict[str, Any]) -> list[UvcronError]:
    errors: list[UvcronError] = []
    for key in config:
        if key not in _KNOWN_KEYS:
            errors.append(
                UvcronError(
                    "unknown_key", f"Unknown key '{key}' in [tool.uvcron].", _hint(key, _KNOWN_KEYS)
                )
            )

    if "schedule" in config and (err := validate_cron(config["schedule"])):
        errors.append(err)
    for key in ("timezone", "target"):
        if key in config and not isinstance(config[key], str):
            errors.append(
                UvcronError("invalid_value", f"{key} must be a string.", f'set {key} = "..."')
            )
    timezone = config.get("timezone")
    if isinstance(timezone, str) and not _is_zone(timezone):
        errors.append(
            UvcronError(
                "invalid_timezone",
                f"Unknown timezone {timezone!r}.",
                _hint(timezone, sorted(zoneinfo.available_timezones()), 'e.g. "Europe/Lisbon"'),
            )
        )
    target = config.get("target")
    if not errors and target == "github" and isinstance(config.get("schedule"), str):
        try:
            to_utc(config["schedule"], standard_offset(timezone, datetime.now(UTC).year))
        except UvcronError as e:
            errors.append(e)
    if isinstance(target, str) and target not in _TARGETS:
        errors.append(
            UvcronError("invalid_target", f"Unknown target {target!r}.", _hint(target, _TARGETS))
        )
    on_failure = config.get("on_failure", {})
    if not isinstance(on_failure, dict) or set(on_failure) - {"issue"}:
        errors.append(
            UvcronError(
                "invalid_value",
                "on_failure supports one handler: issue, a GitHub issue per failing task.",
                "write it as on_failure = { issue = true }",
            )
        )
    elif not isinstance(on_failure.get("issue", False), bool):
        errors.append(
            UvcronError(
                "invalid_value",
                "on_failure.issue must be true or false.",
                "write it as on_failure = { issue = true }",
            )
        )
    timeout = config.get("timeout")
    if timeout is not None and (
        isinstance(timeout, bool) or not isinstance(timeout, int | float) or timeout <= 0
    ):
        errors.append(
            UvcronError(
                "invalid_value",
                f"timeout {timeout!r} must be a positive number of minutes.",
                "set timeout = 30",
            )
        )
    if "secrets" in config:
        errors.extend(_validate_secrets(config["secrets"]))
    setup = config.get("setup")
    if setup is not None and (
        not isinstance(setup, list) or not all(isinstance(c, str) and c.strip() for c in setup)
    ):
        errors.append(
            UvcronError(
                "invalid_value",
                "setup must be a list of shell commands.",
                'set setup = ["npm install -g some-cli@1.2.3"]',
            )
        )
    return errors


def _validate_secrets(secrets: Any) -> list[UvcronError]:
    if not isinstance(secrets, dict):
        return [
            UvcronError(
                "invalid_secret",
                "secrets must be a table.",
                "add '# [tool.uvcron.secrets]', then one 'NAME = { help = \"...\" }' per line",
            )
        ]
    errors: list[UvcronError] = []
    for name, spec in secrets.items():
        if not SECRET_NAME.fullmatch(name) or name.startswith("GITHUB_"):
            errors.append(
                UvcronError(
                    "invalid_secret_name",
                    f"Secret name {name!r} is not valid.",
                    "use UPPER_SNAKE_CASE, not starting with a digit or GITHUB_",
                )
            )
        if not isinstance(spec, dict):
            errors.append(
                UvcronError(
                    "invalid_secret",
                    f"Secret {name} must be a table.",
                    f'write {name} = {{ help = "..." }}',
                )
            )
            continue
        for key, value in spec.items():
            if key not in _SECRET_FIELDS:
                errors.append(
                    UvcronError(
                        "invalid_secret",
                        f"Unknown field '{key}' in secret {name}.",
                        _hint(key, _SECRET_FIELDS),
                    )
                )
            elif not isinstance(value, str):
                errors.append(
                    UvcronError(
                        "invalid_secret", f"{name}.{key} must be a string.", f'set {key} = "..."'
                    )
                )
            elif key == "pattern":
                try:
                    re.compile(value)
                except re.error as e:
                    errors.append(
                        UvcronError(
                            "invalid_secret",
                            f"{name}.pattern is not a valid regex: {e}.",
                            "fix the regular expression",
                        )
                    )
    return errors


def _is_zone(name: str) -> bool:
    try:
        zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        return False
    return True


def _hint(value: str, choices: Any, fallback: str | None = None) -> str:
    match = difflib.get_close_matches(value, list(choices), n=1)
    if match:
        return f"did you mean '{match[0]}'?"
    return f"use {fallback}" if fallback else f"use one of: {', '.join(choices)}"
