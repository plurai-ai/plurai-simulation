"""The decoder and encoder shared by every codec, and the table of how the harnesses differ.

Claude Code and Codex send the same payload shape (snake_case, one ``hook_event_name``), and the first
three harnesses answer in the same few JSON objects. ``SHAPES`` holds what differs; ``claude.py`` and
``codex.py`` bind ``decode`` and ``encode`` to their row, and ``copilot.py`` and ``cursor.py`` read the
shared ``encode`` and decode their own payloads. Cursor CLI answers in fields of its own (``flat_output``).

Stdlib only, importable under the oldest interpreter ``python3`` can resolve to (``hooklib/_hookfail.py``
explains the floor).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import registry

from _harness import answers, reinject, stop_reason, wire
from _harness.model import Decision, Event


@dataclass(frozen=True)
class Shape:
    """One harness's decoding and encoding differences."""

    #: Judges the tool result's ``tool_response``. None: the harness's ask results are never read as answers
    #: (Codex's async tool returns only that the question was shown), so ``answered`` stays False.
    answer_reader: Callable[[Any], bool] | None = None
    #: Whether the payload's ``stop_hook_active`` is read, on a harness that sends it.
    reads_stop_hook_active: bool = False
    #: The native name of the ask tool that waits for an answer. Codex's registry matches both of its ask
    #: tools; this one is told apart by the name.
    blocking_ask_tool: str | None = None
    #: Whether ``additionalContext`` nests in ``hookSpecificOutput`` (Claude Code, Codex) or sits at the
    #: top level, the only place Copilot reads it.
    nests_context: bool = True
    #: Whether a ``rewrite`` is sent as ``updatedInput``. Codex applies it only together with ``allow``,
    #: and that ``allow`` skips Codex's own approval prompt, so a rewrite there is dropped: sending it
    #: would grant an approval the user withheld.
    applies_rewrite: bool = True
    #: Whether a ``notice`` travels as context. Codex's parser rejects a field it does not know and
    #: ``systemMessage`` is not among the keys it was seen to accept, so a notice that rides on no other
    #: output is sent as context, and one that rides on context is appended to its text. A notice beside
    #: a deny, a stop block or a rewrite is dropped: the reason or the rewrite is what the model needs.
    notice_is_context: bool = False
    #: Whether a correction at a Stop (``Decision.feedback``) is sent as ``additionalContext`` under ``Stop``. Claude Code
    #: shows that as feedback, not as an error, and the model acts on it. Copilot and Codex have no measured channel
    #: of that kind at Stop, so their corrections stay blocks.
    stop_feedback_as_context: bool = False
    #: Whether the harness reads its answer from top-level fields of its own (Cursor CLI: ``permission``,
    #: ``user_message``, ``agent_message``, ``updated_input``, ``followup_message``, ``additional_context``) and not from
    #: the Claude Code objects the other harnesses accept. It has no field for a notice, so a notice is dropped.
    flat_output: bool = False
    #: The text a stop block carries, from ``(session_id, reason)``, on a harness that returns the block's reason as the
    #: prompt of a new turn and shows that prompt as the user's message (Copilot): ``stop_reason.render_for`` shows a
    #: note there and keeps the reason for the prompt that comes back. Cursor CLI sends no flag on the stop that follows
    #: a block, so ``reinject.kept`` records the reason, which its decoder reads to know that stop is a retry, and carries
    #: it as it is. None: the block carries the reason as it is.
    block_stop_text: Callable[[str, str], str] | None = None


SHAPES: dict[str, Shape] = {
    # A lambda, so the reader is looked up in ``answers`` when an event is read, not when this table loads.
    "claude": Shape(answer_reader=lambda result: answers.claude(result), stop_feedback_as_context=True),
    "copilot": Shape(nests_context=False, block_stop_text=stop_reason.render_for),
    "codex": Shape(
        reads_stop_hook_active=True,
        blocking_ask_tool="request_user_input",
        applies_rewrite=False,
        notice_is_context=True,
    ),
    "cursor": Shape(flat_output=True, block_stop_text=reinject.kept),
}


def _shape(harness: str) -> Shape:
    """``harness``'s row of ``SHAPES``; a harness missing from it or from ``registry.CAPABILITIES`` is a setup error."""
    if harness not in SHAPES or harness not in registry.CAPABILITIES:
        raise ValueError(f"no codec for harness {harness!r}: add a row for it to codec.SHAPES and to registry.CAPABILITIES")
    return SHAPES[harness]


def notices_are_context(harness: str) -> bool:
    """Whether ``harness`` hands a ``notice`` to the model as context rather than showing it to the user."""
    return _shape(harness).notice_is_context


def decode(harness: str, raw: bytes) -> Event:
    """A payload that is not a JSON object decodes to an empty event."""
    shape = _shape(harness)
    payload = wire.json_object(raw)
    tool_input = payload.get("tool_input")
    native_tool = wire.text(payload.get("tool_name"))
    reader = shape.answer_reader
    return Event(
        kind=wire.snake(wire.text(payload.get("hook_event_name"))),
        tool=registry.canonical_tool(harness, native_tool),
        tool_input=tool_input if isinstance(tool_input, dict) else {},
        session_id=wire.text(payload.get("session_id")),
        cwd=wire.text(payload.get("cwd")),
        raw=payload,
        harness=harness,
        transcript_path=wire.text(payload.get("transcript_path")),
        stop_hook_active=shape.reads_stop_hook_active and payload.get("stop_hook_active") is True,
        blocking_ask=native_tool == shape.blocking_ask_tool,
        answered_source=(lambda: reader(payload.get("tool_response"))) if reader else False,
        last_message_source=lambda: wire.text(payload.get("last_assistant_message")),
        **registry.CAPABILITIES[harness],
    )


def _context(shape: Shape, event: Event, text: str) -> dict[str, Any]:
    if not shape.nests_context:
        return {"additionalContext": text}
    if not event.kind:
        raise ValueError("context answers an event, and the payload named none")
    return {"hookSpecificOutput": {"hookEventName": wire.pascal(event.kind), "additionalContext": text}}


def _encode_flat(shape: Shape, decision: Decision, event: Event) -> str:
    """``decision`` in Cursor CLI's fields. A rewrite carries no ``permission``, so Cursor CLI applies the input and leaves
    its approval flow alone; a deny names its reason for the user and for the model; a notice has no field. A stop block
    is a follow-up message, whether it reports a fault or corrects the turn: Cursor CLI has no other channel at a stop."""
    out: dict[str, Any] = {}
    if decision.kind == "deny":
        out = {"permission": "deny", "user_message": decision.text, "agent_message": decision.text}
    elif decision.kind == "rewrite":
        out = {"updated_input": decision.tool_input}
    elif decision.kind == "block_stop":
        text = shape.block_stop_text(event.session_id, decision.text) if shape.block_stop_text else decision.text
        out = {"followup_message": text}
    elif decision.kind == "context":
        out = {"additional_context": decision.text}
    return json.dumps(out) if out else ""


def encode(harness: str, decision: Decision, event: Event) -> str:
    """The stdout for ``decision``: one JSON object, or the empty string for "no opinion".

    A permission decision and a rewrite sit in ``hookSpecificOutput``, a stop block at the top level. A
    rewrite carries no ``permissionDecision``: the harness applies it and leaves its permission flow alone.
    """
    shape = _shape(harness)
    if shape.flat_output:
        return _encode_flat(shape, decision, event)
    out: dict[str, Any] = {}
    if decision.kind == "deny":
        out["hookSpecificOutput"] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": decision.text,
        }
    elif decision.kind == "rewrite":
        if shape.applies_rewrite:
            out["hookSpecificOutput"] = {"hookEventName": "PreToolUse", "updatedInput": decision.tool_input}
    elif decision.kind == "block_stop" and decision.feedback and shape.stop_feedback_as_context:
        out["hookSpecificOutput"] = {"hookEventName": "Stop", "additionalContext": decision.text}
    elif decision.kind == "block_stop":
        out["decision"] = "block"
        out["reason"] = shape.block_stop_text(event.session_id, decision.text) if shape.block_stop_text else decision.text
    elif decision.kind == "context":
        notice = decision.notice if shape.notice_is_context else ""
        out.update(_context(shape, event, f"{decision.text}\n\n{notice}" if notice else decision.text))
    elif decision.kind == "none" and shape.notice_is_context and decision.notice and event.kind:
        out.update(_context(shape, event, decision.notice))
    if decision.notice and not shape.notice_is_context:
        out["systemMessage"] = decision.notice
    return json.dumps(out) if out else ""
