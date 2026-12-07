"""Recognising a block reason that the harness hands back as a prompt.

Copilot answers a Stop block by starting a new turn whose ``UserPromptSubmit`` carries the block's
reason as the prompt. The hooks that read what the user typed would then read the plugin's own text as
the user's. The codec that encodes a block remembers its reason here, per session, and the codec that
decodes the next prompt asks whether the prompt is that reason.

Where the harness shows that prompt as the user's message, the block carries a short note and the full reason waits
in a second file (``DETAIL``) until the prompt comes back; ``waiting_detail`` reads it for that prompt and
``drop_detail`` removes it once the answer carrying it is delivered.

The records are files beside the session's flow markers, which ``flow_cleanup`` removes at session
end. Both halves are best-effort: a record that cannot be written or read means a re-injected reason
is treated as a user prompt, the behaviour without this module, and never a failed hook.

Stdlib only, importable under the oldest interpreter ``python3`` can resolve to (``hooklib/_hookfail.py``
explains the floor).
"""

from __future__ import annotations

from pathlib import Path

#: The file the last block reason is kept in, inside the session's flow directory. Listed in
#: ``flow_cleanup`` so it is swept with the session's other markers.
RECORD = ".last_block_reason"
#: The full reason behind the note a block carried, until the re-injected prompt takes it. ``hooks/gate.sh`` lets a
#: prompt through while it exists, so the reason is delivered even when no flow scope is open any more.
DETAIL = ".last_block_detail"


def _record_path(session_id: str, name: str = RECORD) -> Path | None:
    """Where ``session_id``'s record ``name`` lives, or None for no id or an id that is not a plain name."""
    if not session_id:
        return None  # an empty id would fall through to the environment inside ``flow_dir``
    try:
        from _workdir import flow_dir

        directory = flow_dir({"session_id": session_id})
    except Exception:  # noqa: BLE001 - see the module docstring
        return None
    return None if directory is None else directory / name


def remember(session_id: str, reason: str, detail: str = "") -> bool:
    """Record ``reason`` as the last one this session was blocked with, and ``detail`` as the full reason it stands for
    (none when ``detail`` is empty: a stale one must not ride on a later block). Whether both were written."""
    path, detail_path = _record_path(session_id), _record_path(session_id, DETAIL)
    if path is None or detail_path is None:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(reason, encoding="utf-8")
        if detail:
            detail_path.write_text(detail, encoding="utf-8")
        else:
            detail_path.unlink(missing_ok=True)
    except OSError:
        return False
    return True


def kept(session_id: str, reason: str) -> str:
    """Remember ``reason`` and return it unchanged: the stop block text for a harness that hands the block back as the next
    turn with no prompt event (Cursor CLI), where no hook could deliver a reason kept behind a note."""
    remember(session_id, reason)
    return reason


def clear(session_id: str) -> None:
    """Forget the last block reason of ``session_id``, as a prompt a person typed does."""
    path = _record_path(session_id)
    if path is None:
        return
    try:
        path.unlink()
    except OSError:
        pass


def remembered(session_id: str) -> str | None:
    """The last block reason of ``session_id``, or None when it has no record or none that is readable."""
    path = _record_path(session_id)
    if path is None:
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def is_remembered(session_id: str, prompt: str) -> bool:
    """Whether ``prompt`` is the last block reason of ``session_id``, ignoring surrounding whitespace."""
    reason = remembered(session_id)
    return reason is not None and bool(prompt.strip()) and reason.strip() == prompt.strip()


def waiting_detail(session_id: str) -> str:
    """The full reason waiting behind the last block's note; ``""`` when none waits."""
    path = _record_path(session_id, DETAIL)
    if path is None:
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def drop_detail(session_id: str) -> None:
    """Forget the reason behind the last block's note, once it has reached the model."""
    path = _record_path(session_id, DETAIL)
    if path is not None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
