"""What the prompt hook leaves in a session's flow directory about the prompts a person typed.

Two records, both written by ``flow_arm`` on a harness whose prompt hook runs for every prompt
(``registry.EVERY_PROMPT_HARNESSES``):

* ``PROMPT_MARKER``: its presence says that a prompt hook ran in this session, and its content names the harness.
  Step 0's readiness check reads it: a session whose hooks are ready and that has no prompt marker has no prompt hook
  at all, which on Cursor CLI is a headless ``-p`` run.
* ``TURN_TIMES``: one JSON object per line, ``{"at": <epoch seconds>, "generation": "<id>"}``, appended once per
  prompt in the order the prompts were typed. ``generation`` is the id Cursor CLI gives the turn, empty when the
  payload has none. A transcript row carries no time, so the turn-end check pairs the typed rows of the transcript
  with these lines from the newest end: the last typed row with the last line, and so on back. The record starts at
  the first prompt the plugin saw in the session's run and a resumed session starts it again, so the oldest rows
  may have no line; a row with none is not given a time.

A prompt that two copies of the plugin both see (an imported copy beside a native install) carries one
``generation``, and the second append is skipped: one turn is one line.

Every function is best-effort and never raises: a record that cannot be written leaves the turn-end check without a
time, which it reads as "no evidence", never as a failure.

Stdlib only, importable under the oldest interpreter ``python3`` can resolve to (``hooklib/_hookfail.py`` explains the
floor).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

#: In the session's flow directory. Both names are swept with the session's other markers (``flow_cleanup``).
PROMPT_MARKER = ".prompt_seen"
TURN_TIMES = ".turn_times"


def _directory(session_id: str) -> Path | None:
    """The session's flow directory, or None for no id or an id that is not a plain name."""
    if not session_id:
        return None  # an empty id would fall through to the environment inside ``flow_dir``
    try:
        from _workdir import flow_dir

        return flow_dir({"session_id": session_id})
    except Exception:  # noqa: BLE001 - see the module docstring
        return None


def _last_generation(path: Path) -> str | None:
    """The ``generation`` of the last line of ``path``, or None when there is no readable last line."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        return str(json.loads(lines[-1]).get("generation", "")) if lines else None
    except (OSError, ValueError, AttributeError):
        return None


def stamp(session_id: str, harness: str, generation: str = "", now: float | None = None) -> None:
    """Record that a person typed a prompt in ``session_id``: refresh the marker and append the turn's time."""
    directory = _directory(session_id)
    if directory is None:
        return
    try:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / PROMPT_MARKER).write_text(harness, encoding="utf-8")
        times = directory / TURN_TIMES
        if generation and _last_generation(times) == generation:
            return
        row = json.dumps({"at": round(time.time() if now is None else now, 3), "generation": generation})
        with times.open("a", encoding="utf-8") as handle:
            handle.write(row + "\n")
    except OSError:
        pass


def prompt_seen(session_id: str) -> bool:
    """Whether a prompt hook has run in ``session_id``."""
    directory = _directory(session_id)
    try:
        return directory is not None and (directory / PROMPT_MARKER).is_file()
    except OSError:
        return False


def turn_times(session_id: str) -> list[float]:
    """The times of the prompts typed in ``session_id``, oldest first; a line that is not a time is left out."""
    directory = _directory(session_id)
    if directory is None:
        return []
    try:
        lines = (directory / TURN_TIMES).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    found: list[float] = []
    for line in lines:
        at = _at(line)
        if at is not None:
            found.append(at)
    return found


def _at(line: str) -> float | None:
    try:
        row: Any = json.loads(line)
        at = row.get("at") if isinstance(row, dict) else None
        return float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else None
    except ValueError:
        return None
