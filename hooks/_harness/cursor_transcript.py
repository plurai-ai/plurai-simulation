"""Cursor CLI's session transcript: ``agent-transcripts/<id>/<id>.jsonl``.

A row is ``{"role": "user" | "assistant", "message": {"content": [block, ...]}}``. A block is text or a ``tool_use``
call. A row with no ``role`` (``{"type": "turn_ended", ...}``, which Cursor CLI writes after a turn and drops again when
the next one starts) is bookkeeping: it is never read as a turn, a prompt or a message. The file's last line can be torn
when it is read while Cursor CLI writes it; that line is left out.

A user row holds no time of its own, and its text is wrapped: ``<timestamp>`` names the minute in the local zone, and
``<user_query>`` holds the words. Three kinds of user row exist:

* a prompt a person typed. The prompt hook stamped it when it was sent (``_prompt_record``), and the n-th newest
  typed row is the n-th newest of those stamps. The record starts when the plugin first saw the session, so a row far
  back may have none, and it has no epoch then.
* a block's follow-up: the text of a ``followup_message`` the plugin sent, which Cursor CLI writes exactly as it writes a
  typed turn. Only the plugin's record of the last block's reason tells them apart (``reinject``).
* the sentence Cursor CLI sends the model when a background command ends. It fires no prompt hook.

The last two are ``injected``: they are not a person speaking, and they have no stamp. ``/name`` turns are stored as the
skill's body, so a typed command reads as tag-wrapped text, which ``report_guard`` takes for the harness's own.

A compaction adds two more user rows, and the reader drops both (``_thread``): a copy of the last user row, and once a
context header that starts with ``<available_subagent_types>``. Neither fires a hook, so neither has a stamp, and left in
they would take the stamps of the typed rows behind them. A copy lands inside a turn, so it follows a tool call (or its own
original at once); the same words typed after a turn's closing message are a new prompt and stay.

The record names only the last block's reason, so an older follow-up of a run of blocks reads as a typed row and takes a
stamp from the typed rows behind it. The turn-end guard decides on the newest row, which owns the newest stamp.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from _harness import reinject
from _harness.transcript import Prompt

#: Rows are small, and the rows that decide (the last prompt, what follows it) are the newest ones. A prompt that began
#: before the tail reads as unreadable, which leaves the turn-end rules on.
TAIL_BYTES = 2 * 1024 * 1024

_USER_QUERY = re.compile(r"<user_query>\n?(.*?)\n?</user_query>", re.DOTALL)
_TIMESTAMP = re.compile(r"\A\s*<timestamp>.*?</timestamp>\s*", re.DOTALL)

#: The start of the user row Cursor CLI writes once after a compaction: the subagent types and the glossary.
_COMPACTION_HEADER = "<available_subagent_types>"

#: The start of the sentence Cursor CLI sends when a background command has ended.
_BACKGROUND_DONE = "Briefly inform the user about the task result"


def _tail_rows(path: str) -> list[dict[str, Any]]:
    """The JSON-object rows of the last ``TAIL_BYTES`` of ``path``, oldest first; [] for an unreadable file.

    A last line that does not parse is a row Cursor CLI is still writing, and is left out. An earlier line that does
    not parse ends the read there: rows older than it would answer from a turn the newer rows do not continue."""
    if not path:
        return []
    try:
        file = Path(path)
        size = file.stat().st_size
        with file.open("rb") as handle:
            if size > TAIL_BYTES:
                handle.seek(size - TAIL_BYTES)
                handle.readline()  # the partial line the seek landed inside
            lines = [line for line in handle.read().splitlines() if line.strip()]
    except OSError:
        return []
    rows: list[Any] = []
    for index, line in enumerate(reversed(lines)):
        try:
            rows.append(json.loads(line))
        except ValueError:
            if index == 0:
                continue
            break
    return [row for row in reversed(rows) if isinstance(row, dict)]


def _conversation(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows that are turns of the conversation: the ones with a user or assistant ``role``."""
    return [row for row in rows if row.get("role") in ("user", "assistant")]


def _has_tool_call(row: dict[str, Any]) -> bool:
    return any(isinstance(block, dict) and block.get("type") == "tool_use" for block in _blocks(row))


def _thread(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The conversation's rows without the two user rows a compaction adds: the header, and a copy of the last user row.

    A copy is byte-equal to the user row before it and sits inside a turn: right behind that row, behind a header, or
    behind an assistant row that holds a tool call. The same words typed after a turn's closing message have a text row
    before them and no header, which is what tells a second typed prompt from a copy."""
    kept: list[dict[str, Any]] = []
    last_user: str | None = None
    before: dict[str, Any] | None = None  # the newest row that is not a header
    after_header = False
    for row in _conversation(rows):
        if row["role"] == "user":
            text = _text(row)
            if text.lstrip().startswith(_COMPACTION_HEADER):
                after_header = True
                continue
            inside_a_turn = after_header or before is None or before["role"] == "user" or _has_tool_call(before)
            after_header = False
            if last_user is not None and text == last_user and inside_a_turn:
                before = row
                continue
            last_user = text
        after_header = False
        before = row
        kept.append(row)
    return kept


def _blocks(row: dict[str, Any]) -> list[Any]:
    message = row.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return content if isinstance(content, list) else []


def _text(row: dict[str, Any]) -> str:
    """The text blocks of ``row`` joined by newlines."""
    return "\n".join(
        block["text"]
        for block in _blocks(row)
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
    )


def _unwrap(text: str) -> str:
    """The words inside the ``user_query`` tags of a user row, or the row's text without its ``timestamp`` head when it
    has no such tags (a skill's body)."""
    found = _USER_QUERY.search(text)
    return found.group(1).strip() if found else _TIMESTAMP.sub("", text, count=1).strip()


def _same(left: str, right: str) -> bool:
    """Whether two texts are equal but for the whitespace between words."""
    return " ".join(left.split()) == " ".join(right.split())


def _prompts(path: str, session_id: str) -> list[Prompt]:
    """The user rows of ``path`` as prompts, newest first, each typed one with the time of its stamp.

    The record names only the last block's reason, so an older follow-up of a run of blocks reads as a typed row and takes
    a stamp. The guard decides on the newest row and walks past injected ones, so a typed-looking row behind the newest
    never reads as a person speaking."""
    rows = [row for row in _thread(_tail_rows(path)) if row["role"] == "user"]
    reason = (reinject.remembered(session_id) or "").strip()
    stamps = _stamps(session_id)  # newest first
    found: list[Prompt] = []
    for row in reversed(rows):
        text = _unwrap(_text(row))
        if text.startswith(_BACKGROUND_DONE) or (bool(reason) and _same(text, reason)):
            found.append(Prompt(text, None, injected=True))
        else:
            found.append(Prompt(text, stamps.pop(0) if stamps else None))
    return found


def _stamps(session_id: str) -> list[float]:
    """The times the prompt hook stamped for ``session_id``, newest first; [] when the record cannot be read."""
    try:
        import _prompt_record  # noqa: PLC0415 - hooks/ is on sys.path in a hook process

        return list(reversed(_prompt_record.turn_times(session_id)))
    except Exception:  # noqa: BLE001 - no stamps, no epochs: the caller reads that as "no evidence"
        return []


def turn_prompt(path: str, session_id: str = "") -> Prompt | None:
    """The newest user row of ``path`` as a prompt, or None when the file holds no user row.

    The newest row is what the turn answers: a typed prompt, or a follow-up or background-completion row, which read as
    ``injected``."""
    return next(iter(_prompts(path, session_id)), None)


def prompts_on_thread(path: str, session_id: str = "") -> list[Prompt]:
    """Every user row of ``path`` as a prompt, newest first: the walk ``report_guard`` makes over a thread."""
    return _prompts(path, session_id)


def final_message(path: str) -> str | None:
    """The text of the turn's final assistant message, or None when ``path`` holds none to judge.

    The last assistant row after the last user row, provided it holds no tool call: a row that does is the middle of a
    turn. Empty text is none."""
    rows = _thread(_tail_rows(path))
    last_user = max((i for i, row in enumerate(rows) if row["role"] == "user"), default=-1)
    after = [row for row in rows[last_user + 1 :] if row["role"] == "assistant"]
    if not after or any(isinstance(b, dict) and b.get("type") == "tool_use" for b in _blocks(after[-1])):
        return None
    text = _text(after[-1])
    return text if text.strip() else None
