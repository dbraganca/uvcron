"""uvcron init: install the agent skill in this repo.

The skill is written once, to .agents/skills/uvcron/SKILL.md, where Codex, Cursor, Copilot
and other agents look. Claude Code only reads .claude/skills/, so that gets a symlink to
the same folder. Both are committed, so every teammate's agent finds the skill.
"""

from __future__ import annotations

import os
from importlib.resources import files
from pathlib import Path

from uvcron.backends.base import write_generated
from uvcron.errors import UvcronError

SKILL = Path(".agents/skills/uvcron/SKILL.md")
LINK = Path(".claude/skills/uvcron")
TARGET = Path("../../.agents/skills/uvcron")  # relative, so the link survives a clone


def install_skill() -> dict[str, str]:
    """Write the skill and the Claude Code link: each created | updated | unchanged."""
    text = files("uvcron").joinpath("SKILL.md").read_text()
    skill = write_generated(SKILL, text, str(SKILL))
    if LINK.is_symlink() and Path(os.readlink(LINK)) == TARGET:
        link = "unchanged"
    elif LINK.exists() or LINK.is_symlink():
        raise UvcronError(
            "file_not_generated",
            f"{LINK} exists and isn't uvcron's link to {SKILL.parent}.",
            f"move or delete {LINK}, then run `uvcron init` again",
        )
    else:
        LINK.parent.mkdir(parents=True, exist_ok=True)
        LINK.symlink_to(TARGET, target_is_directory=True)
        link = "created"
    return {"skill": str(SKILL), "file": skill, "claude_link": str(LINK), "link": link}
