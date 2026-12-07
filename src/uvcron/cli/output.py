"""--json vs Rich rendering and the error envelope."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import typer
from rich.console import Console
from rich.markup import escape

from uvcron.errors import UvcronError

console = Console()
err_console = Console(stderr=True)


def emit_json(data: dict[str, Any]) -> None:
    print(json.dumps(data, separators=(",", ":")))


def emit_error(error: UvcronError, as_json: bool) -> None:
    if as_json:
        emit_json(error.to_dict())
    else:
        err_console.print(f"[red]error[/red] {error.code}: {error.message}")
        err_console.print(f"[bold]fix:[/bold] {error.fix}")


@contextmanager
def exit_on_error(as_json: bool) -> Iterator[None]:
    """Emit a UvcronError raised inside the block, then exit 2."""
    try:
        yield
    except UvcronError as e:
        emit_error(e, as_json)
        raise typer.Exit(2) from e


def print_problem(label: str, style: str, problem: UvcronError, indent: str = "  ") -> None:
    console.print(f"{indent}[{style}]{label}[/{style}] {problem.code}: {escape(problem.message)}")
    console.print(f"{indent}  fix: {problem.fix}", markup=False)
