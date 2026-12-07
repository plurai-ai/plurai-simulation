"""Which copies of the plugin run in one session: the record behind Step 0's "one copy" check.

Cursor CLI loads every copy of a plugin it finds, so a native install beside a copy imported from Claude Code starts
every hook twice, each from its own folder. The SessionStart hook of each copy records the real folder it runs from in
the session's flow directory; the readiness check refuses a session whose record holds two.

The record is one folder per line. A copy writes its folder once: a copy that starts the session again only refreshes
the record's time. A record older than ``RECENT_SECONDS`` was left by an earlier run of the same session (a resumed
terminal session never sent a session end, and an updated plugin lives in a folder of its own), so the next write
replaces it: the copies of one run start within moments of each other, and a copy from before is not a second copy now.

Every function is best-effort and never raises: a record that cannot be written is a check that finds one copy, which
is the state before the record existed. Stdlib only, importable under the oldest interpreter ``python3`` can resolve to
(``hooklib/_hookfail.py`` explains the floor).
"""

from __future__ import annotations

import os
import time
from pathlib import Path

#: In the session's flow directory, swept with the session's other markers (``flow_cleanup``).
RECORD = ".plugin_roots"

#: How long a record counts as the current run's. Two copies' SessionStart hooks run together, seconds apart at most.
RECENT_SECONDS = 120.0


def _lines(path: Path) -> list[str]:
    try:
        return [line for line in path.read_text(encoding="utf-8").splitlines() if line]
    except (OSError, UnicodeDecodeError):
        return []


def record(flow_directory: Path, root: str, now: float | None = None) -> None:
    """Add ``root`` (the folder the running copy lives in) to the session's record."""
    path = flow_directory / RECORD
    try:
        flow_directory.mkdir(parents=True, exist_ok=True)
        moment = time.time() if now is None else now
        if path.exists() and moment - path.stat().st_mtime > RECENT_SECONDS:
            path.unlink()
        if root in _lines(path):
            os.utime(path, (moment, moment))
            return
        with path.open("a", encoding="utf-8") as handle:
            handle.write(root + "\n")
    except OSError:
        pass


def roots(flow_directory: Path) -> list[str]:
    """The folders recorded for the session, oldest first, each once."""
    seen: list[str] = []
    for line in _lines(flow_directory / RECORD):
        if line not in seen:
            seen.append(line)
    return seen
