"""What a context overflow looks like, and the one writer of the context hold's overflow marker.

A request longer than the model's limit is refused by the API as ``invalid_request`` with the text "Prompt is too long"
(or "prompt is too long: N tokens > M maximum"), and Claude Code records it as a synthetic assistant row
(``isApiErrorMessage``, ``error: invalid_request``, model ``<synthetic>``). Two hooks read that refusal: ``flow_interrupt``
from the failed turn's ``StopFailure`` payload and the transcript, and ``compact_gate`` from the transcript of the
context it measures. Both decide with the predicates here and record it with ``mark``, so the marker has one shape.

Stdlib only, importable under the oldest interpreter ``python3`` can resolve to (``hooklib/_hookfail.py``).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

#: In the session's flow directory: a request of the session overflowed the model's limit, so the context hold is off for
#: the rest of the session. A re-arm of the window keeps it, and ``flow_cleanup`` removes it with the session.
OVERFLOW_MARKER = ".context_overflow"
#: The error class Claude Code gives the refused request.
OVERFLOW_CLASS = "invalid_request"
#: The refusal's text, lower-cased.
OVERFLOW_TEXT = "prompt is too long"


def says_overflow(value: object) -> bool:
    """Whether an error text, or a structure holding one, is the API's refusal of a prompt over the model's limit."""
    try:
        text = value if isinstance(value, str) else json.dumps(value, default=str)
    except (TypeError, ValueError):
        return False
    return OVERFLOW_TEXT in text.lower()


def row_text(row: dict[str, Any]) -> str:
    """The text content of a transcript row's message: a string, or the ``text`` parts of a list."""
    message = row.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(part.get("text") or "") for part in content if isinstance(part, dict) and part.get("type") == "text")
    return ""


def is_overflow_row(row: object) -> bool:
    """Whether a transcript row is Claude Code's record of a request refused for its length."""
    return (
        isinstance(row, dict)
        and row.get("type") == "assistant"
        and row.get("isApiErrorMessage") is True
        and str(row.get("error") or "").strip() == OVERFLOW_CLASS
        and says_overflow(row_text(row))
    )


def mark(flow: Path) -> bool:
    """Write the overflow marker into the session's flow directory ``flow``; True only when this call created it.

    Created exclusively, so of two writers in one session only the first counts as new: ``flow_interrupt`` grants the one
    dropped-turn rescue on a new marker only. A marker that cannot be written returns False and raises nothing.
    """
    try:
        flow.mkdir(parents=True, exist_ok=True)
        with (flow / OVERFLOW_MARKER).open("x", encoding="utf-8") as handle:
            handle.write(f"{OVERFLOW_CLASS} {int(time.time())}\n")
    except OSError:  # FileExistsError included: an overflow the session already recorded
        return False
    return True
