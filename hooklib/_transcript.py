"""Bounded tail reads of the session transcript (the hook payload's ``transcript_path``).

Shared by the hooks that decide on what the session last SAID rather than on a marker:
``flow_interrupt`` (did the main thread's last turn end on an API error?), ``report_guard``
(did the USER speak since the flow window was armed?) and ``compact_gate`` (how large is the
context, and on which model?). The transcript is JSONL and can be
megabytes; the rows that decide are the newest ones, so a bounded tail read is size-independent.

Stdlib only, and never raises: an unreadable or missing transcript yields no rows, which every
caller reads as its safe answer.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

#: An id that is safe as one path component.
_PATH_COMPONENT = re.compile(r"[A-Za-z0-9_-]+")


def subagent_transcript(main_path: str, agent_id: object) -> str | None:
    """A subagent's own transcript, from the main session's: ``<main path without .jsonl>/subagents/agent-<id>.jsonl``.

    Claude Code hands a hook the MAIN transcript's path even for a subagent's event, and keeps the subagent's file in a
    folder named after the main file. None when there is no main path or ``agent_id`` is not one safe path component (a
    payload value must not steer the read to another file).
    """
    if not main_path or not isinstance(agent_id, str) or not _PATH_COMPONENT.fullmatch(agent_id):
        return None
    return str(Path(main_path).with_suffix("") / "subagents" / f"agent-{agent_id}.jsonl")


def rows_newest_first(path_str: str, *, tail_bytes: int) -> Iterator[object]:
    """The transcript's parsed rows, newest first, from at most its last ``tail_bytes``.

    Stops at the first row that does not parse: that is a row mid-write or a truncated tail, and
    reading PAST it would answer from an older turn — a confident wrong answer either way. A blank
    line is not a row and is skipped, not read as a truncation. Rows are yielded as parsed (not
    necessarily dicts); the caller decides what a row means.
    """
    for row, _size in sized_rows_newest_first(path_str, tail_bytes=tail_bytes):
        yield row


def sized_rows_newest_first(path_str: str, *, tail_bytes: int) -> Iterator[tuple[object, int]]:
    """``rows_newest_first`` with the size in bytes of each row's line, for a reader that weighs rows by their bytes."""
    if not path_str:
        return
    try:
        path = Path(path_str)
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > tail_bytes:
                handle.seek(size - tail_bytes)
                handle.readline()  # discard the partial line the seek landed inside
            lines = handle.read().splitlines()
    except OSError:
        return
    for raw in reversed(lines):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except Exception:  # noqa: BLE001 - see the docstring: an unparseable row ends the read
            return
        yield row, len(raw)


def object_rows(path_str: str, *, tail_bytes: int) -> list[dict[str, Any]]:
    """The tail's rows that are JSON objects, newest first: what every harness's reader walks."""
    return [row for row in rows_newest_first(path_str, tail_bytes=tail_bytes) if isinstance(row, dict)]
