"""Errors carry a stable code and the action that fixes them."""

from __future__ import annotations


class UvcronError(Exception):
    """A usage or configuration error. Exit code 2."""

    def __init__(self, code: str, message: str, fix: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.fix = fix

    def to_dict(self) -> dict[str, str]:
        return {"error": self.code, "message": self.message, "fix": self.fix}
