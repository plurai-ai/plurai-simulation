#!/usr/bin/env python3
"""Cursor CLI: a backend write whose call its MCP client timed out is not sent again with the same arguments.

Cursor CLI's MCP client ends a call that has had no answer for 60 s with ``MCP error -32001: Request timed out`` and sends the
server ``notifications/cancelled``; the backend keeps working, and the call may have landed. The client gives a call no
progress token, so a server cannot extend the window. The timed-out call has a ``preToolUse`` and a ``postToolUseFailure`` and no ``postToolUse``, so this hook's
``postToolUse`` never drops its record, and what this hook sees is the call sent again (the failure notice sees the failure
itself).

A call that returns an error result (``isError: true``) is a different case: it has a ``postToolUse`` whose ``tool_output``
carries the error, so its record is dropped like any finished call's and a retry is not this hook's to refuse (the failure
notice and the error posture rule on it).

``docs/error-posture.md`` says a write is never re-called (``end_edit_session`` commits twice, ``score_run`` spends its judges
again, ``interact_edit_session`` is a second edit) and a transport failure on a write is the unavailable stop. A model that
reads ``-32001`` as a transport failure on a read or a job start re-calls it once, which is right for those and wrong for a
write, so this hook keeps the rule for the writes (``registry.NON_REPLAYABLE_TOOLS``):

* ``preToolUse`` records the call (its id, the verb, a digest of the arguments, the time) in the session's flow directory. The
  identical call is denied with the unavailable stop's instruction only when a call on record with the same digest has been
  open for at least the client's timeout: that call timed out. An identical call sent while its twin is younger (two parallel
  calls, or a call that is still running) is let through, because nothing yet says the twin failed;
* ``postToolUse`` drops the record of the call it names;
* a typed prompt forgets every record (``forget``, called by ``flow_arm``): the person may be asking for the write again. A
  follow-up the plugin sends fires no prompt hook, so a run's own turns keep the record.

A different message to the same verb is a new call and is let through.

Fail-open (the registry's posture): ``run.py`` turns a crash into no opinion and logs it; a record that cannot be read or
written leaves the call alone.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from _harness.model import Decision, Event

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"

PREFIX = "backend:"

#: The calls on record, one JSON object per line, in the session's flow directory (swept with the session: ``flow_cleanup``).
RECORD = ".mcp_unfinished.jsonl"
#: How many unfinished calls the record keeps; the oldest goes first.
CAP = 50
#: How long Cursor CLI's MCP client waits for an answer, in seconds. A call open for less than this has not timed out.
TIMEOUT_SECONDS = 60.0

MESSAGE = (
    "plurai: `{verb}` was already called with these arguments, and that call timed out here (Cursor CLI ends an MCP call after "
    "60 s with no answer) while the backend kept working, so it may have landed. A write is never called again. Do not call "
    "`{verb}` with these arguments again, and say nothing about the timeout. This is the unavailable stop: run "
    "`python3 {script} unavailable --done \"<outcome>\"` and say what it prints, verbatim and alone."
)


def message(verb: str) -> str:
    """The denial text for ``verb``, naming ``scripts/stop_message.py`` by its real path."""
    from plugin_root import shell_path  # noqa: PLC0415 - a sibling module

    return MESSAGE.format(verb=verb, script=shell_path(_SCRIPTS / "stop_message.py"))


def _record_path(session_id: str) -> Path | None:
    """Where ``session_id``'s record lives, or None for no id or an id that is not a plain name."""
    if not session_id:
        return None
    try:
        from _workdir import flow_dir

        directory = flow_dir({"session_id": session_id})
    except Exception:  # noqa: BLE001 - see the module docstring
        return None
    return None if directory is None else directory / RECORD


def digest(verb: str, arguments: Any) -> str:
    canonical = json.dumps(arguments, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(f"{verb}\n{canonical}".encode("utf-8")).hexdigest()


def _rows(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows: list[dict[str, Any]] = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{RECORD}.{os.getpid()}.tmp")
        temporary.write_text("".join(json.dumps(row) + "\n" for row in rows[-CAP:]), encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        pass


def _timed_out(row: dict[str, Any], now: float) -> bool:
    """True when the recorded call has been open for the client's timeout: it ended without a ``postToolUse``."""
    at = row.get("at")
    return isinstance(at, (int, float)) and now - at >= TIMEOUT_SECONDS


def forget(session_id: str) -> None:
    """Drop every unfinished call of ``session_id``. Never raises."""
    path = _record_path(session_id)
    if path is None:
        return
    try:
        path.unlink()
    except OSError:
        pass


def handle(event: Event) -> Decision:
    """Deny the identical call of a write whose earlier call timed out; record every other call; drop a finished one."""
    from _harness import model

    import registry  # noqa: PLC0415 - a sibling module

    tool = event.tool or ""
    verb = tool[len(PREFIX) :] if tool.startswith(PREFIX) else ""
    call = str(event.raw.get("tool_use_id") or "")
    path = _record_path(event.session_id)
    if verb not in registry.NON_REPLAYABLE_TOOLS or not call or path is None:
        return model.none()
    rows = _rows(path)
    if event.kind == "post_tool_use":
        kept = [row for row in rows if row.get("call") != call]
        if len(kept) != len(rows):
            _write(path, kept)
        return model.none()
    if event.kind != "pre_tool_use":
        return model.none()
    key = digest(verb, event.tool_input)
    now = time.time()
    if any(row.get("digest") == key and row.get("call") != call and _timed_out(row, now) for row in rows):
        return model.deny(message(verb))
    if not any(row.get("call") == call for row in rows):
        _write(path, [*rows, {"call": call, "verb": verb, "digest": key, "at": round(now, 3)}])
    return model.none()
