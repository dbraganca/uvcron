"""--json vs Rich rendering and the error envelope."""

from __future__ import annotations

import json
from typing import Any

from rich.console import Console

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
