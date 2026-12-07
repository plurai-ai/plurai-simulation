"""How a Stop block's reason is rendered on a harness that shows it in the chat as the user's message.

A harness whose ``Shape.block_stop_text`` is ``render_for`` returns a Stop block's reason as the prompt of a new turn,
and its chat shows that prompt as if the user had typed it. The reasons the hooks write are for the model: the next command to run, a
script's path, the guard's names for what it checks. Shown as the user's words they are confusing at best, so such a
harness shows ``NOTE`` instead, and the full reason reaches the model as context on the prompt that comes back
(``reinject.waiting_detail``, read by ``flow_arm``). ``codec.encode`` renders every stop block through that field, so
no producer of a reason needs to know which harness it runs on.

Why that channel: the re-injected prompt is the next thing the model reads, the ``UserPromptSubmit`` hooks already see
it (the decoder names it ``reinjected``), and Copilot hands ``additionalContext`` from that event to the model (measured).
Copilot keeps what its chat shows of a prompt apart from what the model reads
(``content`` and ``transformedContent`` in ``events.jsonl``); whether its chat shows hook context is not measured. A
file the note names would need no such check, but its path would show in the chat and cost the model a read.

Stdlib only, importable under the oldest interpreter ``python3`` can resolve to (``hooklib/_hookfail.py`` explains the
floor).
"""

from __future__ import annotations

from _harness import reinject

#: What the chat shows in place of a Stop reason. One fixed line: the decoder recognises the prompt that comes back by
#: comparing it with the last one sent, and a user reading it learns only that the assistant has more to do.
NOTE = (
    "Note from the simulation plugin to the assistant, not a message from the user: your turn is not finished. Follow "
    "the plugin instructions attached to this note, and do not reply to the note itself."
)

#: The line the full reason opens with when it is handed to the model as context.
DETAIL_LEAD = "Plugin instructions for the note above (the user does not see them): "


def render_for(session_id: str, reason: str) -> str:
    """The text a stop block with ``reason`` carries in ``session_id`` on a harness that shows it as the user's message.

    The block's text is remembered so the decoder knows the prompt that comes back (``reinject``). ``NOTE`` is shown only
    while ``reason`` waits for the model; a reason that could not be kept is shown as it is, since a note alone would
    leave the model with nothing to act on."""
    if reinject.remember(session_id, NOTE, reason):
        return NOTE
    reinject.remember(session_id, reason)
    return reason


def as_context(detail: str) -> str:
    """``detail`` as the context of the re-injected prompt."""
    return DETAIL_LEAD + detail
