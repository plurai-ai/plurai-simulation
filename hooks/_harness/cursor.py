"""Cursor CLI codec: its stdin payloads in, its stdout fields out. See ``codec`` for the encoder.

Cursor CLI sends every event as a snake_case object whose ``hook_event_name`` is camelCase (``preToolUse``,
``beforeSubmitPrompt``). Five things differ from the shared decoder's reading:

* The working directory is the first of ``workspace_roots``. The payload's own ``cwd`` is empty on a shell call and
  absent on the others, and a path a call names is the model's to choose, so it never moves the session.
* The tool result is ``tool_output``, a JSON object serialised into a string. It is parsed into
  ``raw["tool_response"]``, where the hooks read it on every harness. A result that is not JSON (an anonymised
  recording, a tool that returns text) stays the text it was.
* At a ``stop`` the final message is read from the transcript (``cursor_transcript``), because the payload carries none.
  The payload carries no retry flag either: a stop that finds the plugin's record of the last block's reason is a retry
  (``reinject``), and a typed prompt clears the record.
* A failed call arrives as ``postToolUseFailure`` with the call's output in ``error_message`` and no ``tool_output``. The
  text is also ``raw["error"]``, where the hooks read a failed call's text on every harness.
* ``user_email`` is dropped. It is the account's address, and nothing the plugin writes or starts may carry it.
* An MCP tool is named ``MCP:<verb>`` with no server, so ``registry.canonical_tool`` reads it as a verb of the plugin's
  backend.
"""

from __future__ import annotations

import json
from typing import Any

import registry

from _harness import codec, reinject, wire
from _harness.model import Decision, Event

#: Payload fields no hook may see: the account's address.
_DROPPED = ("user_email",)

#: ``hook_event_name`` values whose snake-cased form is not the event's name in the registry.
_EVENT_KINDS = {"beforeSubmitPrompt": "user_prompt_submit"}


def _workspace_root(payload: dict[str, Any]) -> str:
    roots = payload.get("workspace_roots")
    first = roots[0] if isinstance(roots, list) and roots else ""
    return wire.text(first)


def _tool_response(payload: dict[str, Any]) -> dict[str, Any]:
    """The ``tool_response`` entry for ``payload``: the parsed ``tool_output``, the text itself when it is not JSON,
    and nothing for an event that carries no result."""
    output = payload.get("tool_output")
    if not isinstance(output, str) or not output:
        return {}
    try:
        return {"tool_response": json.loads(output)}
    except ValueError:
        return {"tool_response": output}


def _error(payload: dict[str, Any]) -> dict[str, Any]:
    """The ``error`` entry for ``payload``: the ``error_message`` of a failed call, and nothing for an event without one."""
    message = payload.get("error_message")
    return {"error": message} if isinstance(message, str) and message else {}


def _last_message(kind: str, transcript_path: str) -> str | None:
    """The final assistant message of a ``stop``, read from its transcript: None when the transcript supplies none (a
    guard reads that as "cannot judge"). Another event has no message to name, and its ``last_message`` stays ``""``."""
    if kind != "stop":
        return ""
    try:
        # Imported here: the reader is needed by one event, and a decoder that cannot import it must still decode the
        # others, the tool guards' among them.
        from _harness import cursor_transcript  # noqa: PLC0415

        return cursor_transcript.final_message(transcript_path)
    except Exception:  # noqa: BLE001 - a reader that fails has supplied no message
        return None


def decode(raw: bytes) -> Event:
    payload = wire.json_object(raw)
    tool_input = payload.get("tool_input")
    named = wire.text(payload.get("hook_event_name"))
    kept = {key: value for key, value in payload.items() if key not in _DROPPED}
    kind = _EVENT_KINDS.get(named) or wire.snake(named)
    session_id = wire.text(payload.get("session_id"))
    transcript_path = wire.text(payload.get("transcript_path"))
    return Event(
        kind=kind,
        tool=registry.canonical_tool("cursor", wire.text(payload.get("tool_name"))),
        tool_input=tool_input if isinstance(tool_input, dict) else {},
        session_id=session_id,
        cwd=_workspace_root(payload),
        raw={**kept, **_tool_response(payload), **_error(payload)},
        harness="cursor",
        transcript_path=transcript_path,
        stop_hook_active=kind == "stop" and reinject.remembered(session_id) is not None,
        last_message_source=lambda: _last_message(kind, transcript_path),
        **registry.CAPABILITIES["cursor"],
    )


def encode(decision: Decision, event: Event) -> str:
    return codec.encode("cursor", decision, event)
