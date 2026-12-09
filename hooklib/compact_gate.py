#!/usr/bin/env python3
"""The context hold (PreCompact hook, Claude Code only).

Inside a flow window the plugin keeps the conversation's full context: this hook blocks Claude Code's automatic
compaction until the context nears the model's real limit. Claude Code compacts a native-1M model near 400K tokens
by default, and a compaction keeps at most 5,000 tokens of each invoked skill, so a flow whose skill is 45-70K tokens
continues after each compaction with a fraction of its instructions and re-reads the rest.

THE RULE. The hook answers ``{"decision": "block"}`` when all of these hold, and nothing otherwise:

1. the trigger is ``auto``: a ``/compact`` the user typed is never blocked;
2. a flow window stands in the session's flow directory (``~/.plurai/flow/<session id>/``);
3. ``PLURAI_SIM_CONTEXT_HOLD`` is not exactly ``0`` in the environment that started Claude Code;
4. no request of the session has overflowed the model's limit: the flow directory holds no overflow marker, and the
   measured transcript shows no overflow since its last usage or compaction (below). A session that reached its real
   limit once reaches it again;
5. the measured context runs with a 1M window: its model is a held family at or above its floor (``FLOORS``), the
   native-1M families, and ``CLAUDE_CODE_DISABLE_1M_CONTEXT`` is not set to a true value (with it set, Claude Code
   gives those models a 200K window and compacts at that boundary). The model is the one of the newest assistant row
   that names a model other than ``<synthetic>``; any other id there (a gateway alias, an older family) means no hold.
   After a ``/model`` switch the hold judges by the previous model's row until the new model's first reply is in the
   transcript, so the first request on a model with a smaller window can fail once, at the cost of any overflow;
6. the estimated size of the measured context is below ``CEILING``.

The window is read from the session's directory only, never from the agent-directory fallback the other hooks also
search: that search starts a ``git`` process, and a window this hook does not find only leaves Claude Code's own
compaction in place.

AN OVERFLOW IS REMEMBERED TWO WAYS. The hold cannot see the request it lets through: Claude Code writes the refusal of
the current request to the transcript only after this hook has answered, so an overflow is known from an earlier turn.
``flow_interrupt`` writes the overflow marker from the failed turn's ``StopFailure``, which covers an interactive
session and grants the dropped-turn rescue. A headless run (``claude -p``) ends on the failed turn and cuts that hook off
before it can write, but its error row stays in the transcript; when the session is resumed, the first request
overflows again and Claude Code asks for a compaction. So this hook also reads the transcript: a refusal row
(``_context_overflow.is_overflow_row``) newer than the last non-zero usage and the last compact boundary means this
context overflowed and nothing has compacted since. The compaction goes through, and the hook writes the marker so the
hold stays off for the rest of the session. A marker it cannot write changes nothing in that answer. A subagent's
refusal is read from the subagent's own transcript; the marker goes to the session's flow directory either way. When a
subagent's request is refused, the subagent ends and the main turn goes on with a failed tool result, so
``StopFailure`` fires in a live process and ``flow_interrupt`` writes the marker; the next subagent and the main session
are then not held, and Claude Code's own compaction keeps them below the limit.

THE MEASURED CONTEXT is the main transcript, or a subagent's own when the payload carries ``agent_id``: the payload's
``transcript_path`` names the main session's file even for a subagent's compaction, and the subagent's file sits beside
it as ``<main transcript without .jsonl>/subagents/agent-<agent id>.jsonl`` (``_transcript.subagent_transcript``). Every row of a subagent's file is flagged ``isSidechain``, so
the sidechain filter applies to the main transcript only, where it keeps a subagent's rows out of the main context.

THE ESTIMATE is the last usage total with a non-zero sum plus, at three bytes a token, everything that entered the
context after that request was sent. Claude Code writes one API response as several assistant rows, one per content
block, each with the response's ``message.id`` and the same usage, and writes the results of its parallel tool calls
between and after them. So the counted bytes are those of the ``user`` and ``attachment`` rows after the response's
FIRST row (the oldest assistant row with that id), plus every ``user``, ``assistant`` and ``attachment`` row of later
responses; the response's own rows are not added, because their content is in the usage's output tokens. A ``user`` row
is weighed by its ``message`` alone, as compact JSON: a tool-result row repeats the result outside the message
(``toolUseResult``), and its whole line would count the result twice. Counting only
the rows after the response's newest row reads a turn of parallel reads at a fraction of its size. A base row with no
``message.id`` counts the rows after it. A usage of zeros is skipped: Claude Code writes one on the synthetic row of a
failed request, and taking it as the last usage reads a context near the limit as almost empty. Other row types are
not counted: ``api-request-blob`` rows repeat the request bodies, and counting them would count the content twice. A
``compact_boundary`` row starts the estimate again from zero, and ends the walk back through a response.

Rows come from a bounded tail of the file, so the hook costs the same on a long session. A tail that holds neither a
non-zero usage nor a compact boundary gives no estimate, and the compaction goes through. That is the safe direction:
the rows read are only a lower bound with no base under them, and a hold the hook cannot show to be below the ceiling
could send a request past the model's limit. The tail is sized so this case means a context near the ceiling anyway:
the counted rows after the last usage reach the ceiling at about 2.7 MB, and the uncounted request bodies repeat about
as much again.

Fail-open (the registry's posture): any error, an unreadable transcript, an unknown model or a payload the hook cannot
read lets the compaction through, which is what Claude Code does without the plugin. The answer for an allowed
compaction is empty, because Claude Code reads a PreCompact hook's stdout as instructions for the summary. Claude Code
discards the block's reason; the hook log keeps it, so the reason names the context measured and its estimate.
"""

from __future__ import annotations

import json
import os
import re
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from _harness.model import Decision, Event

FLOW_MARKER = ".plurai_flow_active"
#: The off switch: exactly ``0`` turns the hold off.
SWITCH = "PLURAI_SIM_CONTEXT_HOLD"
#: Claude Code's switch that runs the native-1M models with a 200K window; any value but these turns it on.
NO_1M_WINDOW = "CLAUDE_CODE_DISABLE_1M_CONTEXT"
_FALSE_VALUES = ("", "0", "false", "no", "off")
#: Estimated tokens at or above which a compaction goes through: below the 1M limit by more than one turn's growth.
CEILING = 900_000

#: A model id's family and version, wherever a provider puts the id (``claude-opus-4-7-20260115``,
#: ``claude-opus-4-8@20260301``, ``us.anthropic.claude-sonnet-5-v1:0``). The minor version is one or two digits, so a
#: date suffix is never read as one.
_MODEL = re.compile(r"(?:^|[./])claude-(fable|sonnet|haiku|opus)-(\d+)(?:-(\d{1,2}))?(?=$|[-@:\[])")
#: The held families and the first version of each that runs with a 1M window by default. A newer version is held with
#: no change here.
FLOORS = {"fable": (0, 0), "sonnet": (5, 0), "haiku": (5, 5), "opus": (4, 7)}

#: The model Claude Code names on the row it writes for a failed request: no model ran.
SYNTHETIC_MODEL = "<synthetic>"

_COUNTED = ("user", "assistant", "attachment")
_USAGE_FIELDS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")
_BYTES_PER_TOKEN = 3
_TAIL_BYTES = 8 * 1024 * 1024


class Scan(NamedTuple):
    """What the tail of a transcript shows; None for what it does not."""

    #: The newest model id named by an assistant row (``<synthetic>`` and rows without one name none).
    model: str | None
    #: Estimated tokens of the context (see the module docstring).
    estimate: int | None
    #: A refusal of a request over the model's limit is newer than the row the estimate starts from.
    overflowed: bool


def one_million_window() -> bool:
    """Whether Claude Code runs the native-1M models with their 1M window: ``NO_1M_WINDOW`` is unset or false."""
    return os.environ.get(NO_1M_WINDOW, "").strip().lower() in _FALSE_VALUES


def held(model: str) -> bool:
    """Whether ``model`` is a held family at or above its floor. An id that names no known family (an alias, an older
    naming such as ``claude-3-5-sonnet-…``) is not held."""
    found = _MODEL.search(model)
    return found is not None and (int(found.group(2)), int(found.group(3) or 0)) >= FLOORS[found.group(1)]


def _usage_total(message: Any) -> int:
    usage = message.get("usage") if isinstance(message, dict) else None
    if not isinstance(usage, dict):
        return 0
    return sum(value for value in (usage.get(name) for name in _USAGE_FIELDS) if isinstance(value, int))


def _weight(row: dict[str, Any], size: int) -> int:
    """The bytes a counted row adds: a ``user`` row's ``message`` as compact JSON, any other row's line. A tool-result
    row repeats its result outside the message (``toolUseResult``), and the model sees only the message. ASCII-escaped
    JSON is never shorter than the text it holds."""
    message = row.get("message")
    if row.get("type") == "user" and isinstance(message, dict):
        return len(json.dumps(message, separators=(",", ":")))
    return size


def scan(path: str, *, main: bool) -> Scan:
    """What the tail of the transcript at ``path`` shows, newest rows first. ``overflowed``: a refusal of a request over
    the model's limit is newer than the row the estimate starts from (the last non-zero usage or compact boundary).

    The model is the newest assistant row's ``message.model``, whatever id it is: the caller decides whether that id is
    held, so after a switch to a model that is not held (an alias, an older family) an earlier held row does not hold
    the context. Only a row with no model and the ``<synthetic>`` row of a failed request name none. ``main`` skips
    sidechain rows, which in a main transcript are a subagent's.
    """
    from _context_overflow import is_overflow_row  # noqa: PLC0415 - hooks/ is on sys.path at call time
    from _transcript import sized_rows_newest_first  # noqa: PLC0415 - hooks/ is on sys.path at call time

    model: str | None = None
    estimate: int | None = None
    overflowed = False
    after = 0
    # The response that carries the base usage, while the walk back through its rows is open; its pending bytes are the
    # counted rows met since its last row, added only when an older row of the same response shows they came after it.
    base = 0
    response: str | None = None
    pending = 0
    for row, size in sized_rows_newest_first(path, tail_bytes=_TAIL_BYTES):
        if not isinstance(row, dict) or (main and row.get("isSidechain")):
            continue
        kind = row.get("type")
        message = row.get("message")
        if model is None and kind == "assistant" and isinstance(message, dict):
            named = message.get("model")
            if isinstance(named, str) and named.strip() and named != SYNTHETIC_MODEL:
                model = named
        boundary = kind == "system" and row.get("subtype") == "compact_boundary"
        if response is not None:
            if kind == "assistant" and isinstance(message, dict) and message.get("id") == response:
                after, pending = after + pending, 0
            elif kind == "assistant" or boundary:
                estimate, response = base + after // _BYTES_PER_TOKEN, None
            elif kind in _COUNTED:
                pending += _weight(row, size)
        elif estimate is None:
            total = _usage_total(message) if kind == "assistant" else 0
            if total > 0:
                named_response = message.get("id") if isinstance(message, dict) else None
                if isinstance(named_response, str) and named_response:
                    base, response = total, named_response
                else:
                    estimate = total + after // _BYTES_PER_TOKEN
            elif boundary:
                estimate = after // _BYTES_PER_TOKEN
            elif kind in _COUNTED:
                after += _weight(row, size)
                overflowed = overflowed or is_overflow_row(row)
        if model is not None and estimate is not None:
            break
    if response is not None:
        estimate = base + after // _BYTES_PER_TOKEN  # the tail ends inside the response: what it shows is counted
    return Scan(model, estimate, overflowed)


def measured_transcript(event: Event, agent_id: object) -> str | None:
    """The transcript of the context this compaction would shrink, or None when it cannot be named safely."""
    from _transcript import subagent_transcript  # noqa: PLC0415 - hooks/ is on sys.path at call time

    return event.transcript_path if agent_id is None else subagent_transcript(event.transcript_path, agent_id)


def handle(event: Event) -> Decision:
    """Block an automatic compaction the rule holds for (see the module docstring); otherwise no answer at all."""
    from _context_overflow import OVERFLOW_MARKER, mark  # noqa: PLC0415 - hooks/ is on sys.path at call time
    from _harness import model  # noqa: PLC0415 - hooks/ is on sys.path at call time
    from _workdir import flow_dir  # noqa: PLC0415 - hooks/ is on sys.path at call time

    if event.raw.get("trigger") != "auto" or os.environ.get(SWITCH) == "0" or not one_million_window():
        return model.none()
    flow = flow_dir({"session_id": event.session_id})
    if flow is None or not (flow / FLOW_MARKER).is_file() or (flow / OVERFLOW_MARKER).exists():
        return model.none()
    agent_id = event.raw.get("agent_id")
    path = measured_transcript(event, agent_id)
    if path is None:
        return model.none()
    seen = scan(path, main=agent_id is None)
    if seen.overflowed:
        mark(flow)  # never raises: a marker it cannot write leaves the answer as it is
        return model.none()
    if seen.model is None or not held(seen.model) or seen.estimate is None or seen.estimate >= CEILING:
        return model.none()
    label = "main" if agent_id is None else f"subagent {agent_id}"
    # Claude Code reads the top-level block of a Stop at a PreCompact too, and continues uncompacted.
    return model.block_stop(
        f"plurai context hold: the flow keeps its full context ({label} context on {seen.model}, about {seen.estimate:,} tokens, "
        f"below {CEILING:,})."
    )
