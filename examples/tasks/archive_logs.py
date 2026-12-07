# /// script
# requires-python = ">=3.11"
# dependencies = []
#
# [tool.uvcron]
# schedule = "0 20 * * 0"
# timezone = "Europe/Lisbon"
# target = "local"
# timeout = 5
# ///
"""Every Sunday at 20:00, move .log files untouched for 14 days from logs/ to logs/archive/.

Runs on this Mac (launchd), because the files are here. No secrets. A file whose name is
already in the archive is skipped, never overwritten, and fails the run so it gets noticed.
"""

import os
import sys
import time
from pathlib import Path

LOGS = Path("logs")
ARCHIVE = LOGS / "archive"
AGE_DAYS = 14
DRY_RUN = bool(os.environ.get("UVCRON_DRY_RUN"))


def old_logs(now: float) -> list[Path]:
    cutoff = now - AGE_DAYS * 86400
    return sorted(p for p in LOGS.glob("*.log") if p.stat().st_mtime < cutoff)


def main() -> None:
    clashes = 0
    files = old_logs(time.time())
    for path in files:
        target = ARCHIVE / path.name
        if target.exists():
            clashes += 1
            print(f"skipped {path}: {target} already exists", file=sys.stderr)
        elif DRY_RUN:
            print(f"would move {path} -> {target}")
        else:
            ARCHIVE.mkdir(parents=True, exist_ok=True)
            path.rename(target)
            print(f"moved {path} -> {target}")
    verb = "would be archived" if DRY_RUN else "archived"
    print(f"{len(files) - clashes} of {len(files)} old logs {verb}")
    if clashes:
        sys.exit(1)


if __name__ == "__main__":
    main()
