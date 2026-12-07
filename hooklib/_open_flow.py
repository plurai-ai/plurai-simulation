"""The one line a session gives when it ends or resumes with a flow window still open.

A window that stands at a session boundary is a flow that never landed: its last turn ended on an error, a full
context or a closed terminal, and on a harness with no dropped-turn rescue nothing tells the user. The window and its
state survive the session end (``flow_cleanup`` keeps them for a resume), so typing ``continue`` in the resumed session
picks the flow up, and running the command again starts it over. Under ``/simulate`` that command is ``/simulate``:
the stage's own command, typed, ends the run's chain (``flow_arm.clear_simulate_plan``).

A harness that hands notices to the model (``codec.notices_are_context``, Codex) gets nothing at session end, where no
model is left to read it, and at a resumed start the line comes as context that asks the model to tell the user.

A harness that shows no hook notice at all and runs SessionStart only after the first prompt (``Event.notice_on_prompt``,
Copilot) gets the line at the prompt event instead (``prompt_notice``), the one hook output its model is measured to
read. Who armed a window is recorded beside it (``OWNER``: the harness process and the workspace), so a prompt can tell a
flow that died from one still running in another terminal: an owner that is unknown or alive is never announced.

The same prompt event hands the model the window's age once the flow has run past the first wait's range
(``elapsed_context``), so an in-progress line states how long it has run instead of a range it has already passed.
"""

from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from flow_arm import COMMANDS, FLOW_MARKER, SIMULATE_PLAN

if TYPE_CHECKING:
    from _harness.model import Decision, Event


def window_marker(session_dir: Path | None) -> str | None:
    """The text of the window marker in ``session_dir`` (``""`` for an empty one); ``None`` when no window stands."""
    if session_dir is None:
        return None
    try:
        return (session_dir / FLOW_MARKER).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def stopped_line(
    marker: str, harness: str, *, resumed: bool, simulate: bool = False, earlier: bool = False, picking_up: bool = False
) -> str:
    """The line for the user: which command stopped, and how to pick it up or start it over on ``harness``.

    ``simulate``: a ``/simulate`` run's plan stands, so starting over is ``/simulate``. ``earlier``: the window is one
    another, dead session left in this workspace. ``picking_up``: the user has just typed ``continue`` in the resumed
    session, so the line says it is being picked up rather than asking for what they already typed. "" for a marker that
    names no flow command: a line spelling a command that does not exist would send the user to it.
    """
    from session_glossary import command_spelling  # noqa: PLC0415 - hooks/ is on sys.path at call time

    skill = next((name for name, window in COMMANDS.items() if window == marker), None)
    if skill is None:
        return ""
    command = command_spelling(harness, skill)
    again = command_spelling(harness, "simulate") if simulate else command
    if earlier:
        return (
            f"plurai: {command} stopped before it finished in an earlier session. To go on, resume that session and type "
            f"continue to pick it up; to start over, run {again} again."
        )
    if picking_up:
        return f"plurai: {command} stopped before it finished; picking it up from where it stopped. To start over instead, run {again} again."
    pick_up = "type continue to pick it up" if resumed else "resume this session and type continue to pick it up"
    return f"plurai: {command} stopped before it finished. To go on, {pick_up}; to start over, run {again} again."


def stopped_notice(session_dir: Path | None, harness: str, *, resumed: bool, marker: str | None = None) -> Decision:
    """What the hook answers for the window standing in ``session_dir``, read before anything sweeps it. ``marker`` is
    the window marker's text when the caller has already read it (``window_marker``)."""
    from _harness import codec, model  # noqa: PLC0415

    if marker is None:
        marker = window_marker(session_dir)
    line = stopped_line(marker, harness, resumed=resumed, simulate=(session_dir / SIMULATE_PLAN).exists()) if marker and session_dir else ""
    if not line:
        return model.none()
    if codec.notices_are_context(harness):
        return model.context(f"Tell the user once: {line}") if resumed else model.none()
    return model.none().with_notice(line)


# --- The prompt-event channel (``Event.notice_on_prompt``) ---------------------------------------------------------
#: Beside each session's window: the harness process that armed it and the workspace it ran in, ``"<pid> <cwd>"``.
#: Written by every arm (``flow_arm``, ``flow_autoarm``, ``scripts/flow-window.sh arm``) and by a resumed session that
#: took the window over; kept with the window (``flow_cleanup._FLOW_OWNED``).
OWNER = ".flow_owner"
#: Beside a window a later session already told the user about: said once, never again for that window. A new owner
#: (the window armed or taken over again) clears it.
ANNOUNCED = ".flow_announced"
#: A headless run driver continues one flow across sessions (``_suite_window``): its window is never a stopped flow.
_RUN_DRIVER = ".run_driver"
#: Past this many minutes of a standing window, every prompt carries the elapsed figure (the first wait's stated range
#: tops out here: "about 10-20 minutes").
ELAPSED_CONTEXT_AFTER_MINUTES = 20
#: How an in-progress line ends where a dropped turn is picked up again (``report_guard._resume_clause``).
RESUMES_CLAUSE = "this session picks up again by itself"
#: How a line that states its elapsed time ends where nothing picks a dropped turn up: "by then" has nothing to point at
#: once the range is gone, so it names the next check instead.
SO_FAR_NUDGE = f"if nothing changes in the next {ELAPSED_CONTEXT_AFTER_MINUTES} minutes, type continue"
#: What the user types in a resumed session to pick its flow up (the instruction every stopped line gives).
_CONTINUE_RE = re.compile(r"\s*(?:please\s+)?(?:continue|go on|keep going|resume)[\s.!]*", re.IGNORECASE)


def so_far_clause(rescued: bool) -> str:
    """How a line that states its elapsed time ends: the self-resume promise where a dropped turn is rescued, else the nudge."""
    return RESUMES_CLAUSE if rescued else SO_FAR_NUDGE


def _run_start():  # noqa: ANN202 - a module
    scripts = str(Path(__file__).resolve().parent.parent / "scripts")
    if scripts not in sys.path:
        sys.path.append(scripts)
    import run_start  # noqa: PLC0415

    return run_start


def current_owner() -> int | None:
    """The harness process this call runs under (``run_start.owner_pid``), or None when the process table cannot say."""
    try:
        return _run_start().owner_pid(timeout=3)
    except Exception:  # noqa: BLE001 - unknown owner: every reader stays silent
        return None


def _owner(session_dir: Path) -> tuple[int, str] | None:
    try:
        pid, _, cwd = (session_dir / OWNER).read_text(encoding="utf-8").strip().partition(" ")
        return (int(pid), cwd) if pid.isdigit() else None
    except (OSError, ValueError):
        return None


def record_owner(target: Path, cwd: str, *, keep_recorded_cwd: bool = False, take_over: bool = False) -> None:
    """Record this call's harness process as the owner of the window in ``target``, and clear ``ANNOUNCED``: the window
    has a live owner again. ``keep_recorded_cwd``: a recorded workspace wins over ``cwd`` (a shell call runs wherever the
    model cd'd to; a hook's payload names the session's own directory). ``take_over``: a resumed session taking a stopped
    window over, which always rewrites the record (its mtime is where ``window_age`` counts from), even when the process
    id is the one recorded (a process left open overnight, or an id reused after a restart). Never raises; an unknown
    owner writes nothing."""
    from _workdir import FLOW_ROOT  # noqa: PLC0415

    if os.path.realpath(target.parent) != os.path.realpath(FLOW_ROOT):
        return  # an agent-directory window (no session id): never scanned, and that directory is the customer's
    pid = current_owner()
    if pid is None:
        return
    recorded = _owner(target) if keep_recorded_cwd else None
    where = recorded[1] if recorded and recorded[1] else (os.path.realpath(cwd) if cwd else "")
    try:
        # Rewritten only for a new owner: the record's mtime is the take-over time ``window_age`` counts from, so the same
        # session re-arming its own window (a Step 0 re-run after a typed `continue`) must not reset the flow's clock.
        if take_over or _owner(target) != (pid, where):
            (target / OWNER).write_text(f"{pid} {where}", encoding="utf-8")
        (target / ANNOUNCED).unlink(missing_ok=True)
    except OSError:
        pass


def _dead(pid: int) -> bool:
    """Whether ``pid`` is gone (``run_start.alive``). Liveness unknown reads as alive: a live flow is never called dead."""
    try:
        return not _run_start().alive(pid)
    except Exception:  # noqa: BLE001 - liveness unknown: never call a flow dead
        return False


def _headless(session_dir: Path) -> bool:
    try:
        return (session_dir / _RUN_DRIVER).read_text(encoding="utf-8").strip().startswith("headless")
    except OSError:
        return False


def format_elapsed(seconds: float) -> str:
    """``45 min``, ``1 hour 40 min``, ``2 hours``: words, because the guard's clock reader sees no duration in "1 h 40 m"."""
    minutes = max(0, int(seconds // 60))
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    unit = "hour" if hours == 1 else "hours"
    return f"{hours} {unit} {rest} min" if rest else f"{hours} {unit}"


def prompt_notice(event: Event) -> Decision:
    """What the prompt event tells the model about a flow that stopped, on a harness that shows no hook notice.

    Resumed session (same id): its own window stands and the process that armed it is dead -> tell once, then record
    this process as the owner. A typed ``continue`` hears that the flow is being picked up; a typed flow command re-arms
    the window itself and hears nothing. A headless-driven window is never told. New session: on a prompt that types a
    plugin command, the newest window another session left for THIS workspace whose owner is dead, not headless-driven and
    not yet announced -> tell once with the earlier-session wording, then mark every such window announced. An unknown
    owner (no record, no process table) or a live one (a flow running in another terminal) -> nothing."""
    from _harness import model  # noqa: PLC0415
    from _workdir import FLOW_ROOT, flow_dir  # noqa: PLC0415
    from flow_arm import typed_plugin_skill, typed_text  # noqa: PLC0415

    if not event.notice_on_prompt or event.kind != "user_prompt_submit":
        return model.none()
    typed = typed_text(str(event.raw.get("prompt") or ""))
    skill = typed_plugin_skill(typed)
    own = flow_dir({"session_id": event.session_id})
    marker = window_marker(own)
    if marker and own is not None:
        owner = _owner(own)
        # A headless run driver carries its window across processes by design: never a stopped flow, here as below.
        if owner is None or _headless(own) or not _dead(owner[0]):
            return model.none()
        take_over = lambda: record_owner(own, event.cwd or owner[1], take_over=True)  # noqa: E731
        if skill in COMMANDS:
            return model.none().after(take_over)
        simulate = (own / SIMULATE_PLAN).exists()
        line = stopped_line(marker, event.harness, resumed=True, simulate=simulate, picking_up=_CONTINUE_RE.fullmatch(typed) is not None)
        return model.context(_relay(line)).after(take_over) if line else model.none()
    if skill is None or not event.cwd:
        return model.none()
    here = os.path.realpath(event.cwd)
    found: list[tuple[float, Path, str]] = []
    try:
        dirs = [d for d in FLOW_ROOT.iterdir() if d.is_dir() and d != own]
    except OSError:
        dirs = []
    for other in dirs:
        window = other / FLOW_MARKER
        owner = _owner(other)
        if owner is None or owner[1] != here or not window.is_file() or (other / ANNOUNCED).exists() or _headless(other):
            continue
        if not _dead(owner[0]):
            continue
        line = stopped_line(window_marker(other) or "", event.harness, resumed=False, simulate=(other / SIMULATE_PLAN).exists(), earlier=True)
        if line:
            try:
                found.append((window.stat().st_mtime, other, line))
            except OSError:
                continue
    if not found:
        return model.none()
    _, _, line = max(found)

    def _announced() -> None:
        # Every dead window found here is marked, not only the one named: the older ones would otherwise be announced one
        # per later command, each as if it were the flow that just stopped.
        for _, other, _ in found:
            try:
                (other / ANNOUNCED).write_text("", encoding="utf-8")
            except OSError:
                pass

    return model.context(_relay(line)).after(_announced)


def _rescued(harness: str, own: Path) -> bool:
    """Whether a dropped turn of this session is picked up again: ``report_guard._session_rescues_dropped_turn``, read
    off the session's own directory."""
    from cron_gate import HEARTBEAT_UNAVAILABLE  # noqa: PLC0415 - hooks/ is on sys.path at call time
    from flow_cleanup import HEARTBEAT_LAPSED  # noqa: PLC0415
    from registry import has_heartbeat  # noqa: PLC0415

    return has_heartbeat(harness) and not any((own / name).exists() for name in (HEARTBEAT_UNAVAILABLE, HEARTBEAT_LAPSED))


def window_age(marker: Path) -> float | None:
    """Seconds since the window's flow was armed or last taken over: measured from the NEWER of the marker's mtime (the
    arm) and the ``OWNER`` record's beside it (a resumed session rewrites it when it takes the window over), so a flow
    picked up the next day does not count the night it lay dead. Without an owner record it is the marker's age. None
    when the marker cannot be read."""
    try:
        started = marker.stat().st_mtime
    except OSError:
        return None
    try:
        started = max(started, (marker.parent / OWNER).stat().st_mtime)
    except OSError:
        pass
    return max(0.0, time.time() - started)


def elapsed_context(event: Event) -> str:
    """The elapsed figure of this session's standing window, as prompt context, once it is past the first wait's range.

    The model has no clock, so the figure is handed to it at turn start; ``report_guard``'s outrun rule is the backstop.
    The age is :func:`window_age`: since the flow started or was last resumed. While the recorded owner is dead (the
    take-over this prompt triggers is not written yet) there is no figure."""
    from _workdir import flow_dir  # noqa: PLC0415

    own = flow_dir({"session_id": event.session_id})
    if own is None or window_marker(own) is None:
        return ""
    owner = _owner(own)
    if owner is not None and not _headless(own) and _dead(owner[0]):
        # A take-over is pending: this prompt's own answer records the new owner only after it is delivered
        # (``prompt_notice``), so the clock would still count the time the flow lay stopped. Say nothing this turn.
        return ""
    seconds = window_age(own / FLOW_MARKER)
    if seconds is None or seconds < ELAPSED_CONTEXT_AFTER_MINUTES * 60:
        return ""
    figure = format_elapsed(seconds)
    return (
        f"Plugin clock (the user does not see this): this flow has been running {figure} since it started or was last resumed. Any in-progress "
        f"line you write this turn states 'running {figure} so far' in place of a fixed estimate it has already passed, "
        f"and ends '{so_far_clause(_rescued(event.harness, own))}'."
    )


def _relay(line: str) -> str:
    """The prompt context that gets ``line`` on screen. Copilot relays this wording as the reply's first line; a bare
    relay request beside a skill expansion or a typed ``continue`` is not relayed."""
    return (
        "Plugin instruction (the user has not seen this yet): before any tool call or anything else in this reply, write the "
        f"following line to the user as plain text, exactly as it is, as the first thing on screen; then carry on.\n{line}"
    )


def main(argv: list[str]) -> int:
    """``owner <flowdir>``: ``scripts/flow-window.sh arm`` records the harness process running it as the owner of the
    window it armed or resumed. Silent; exit 0 always but on a usage error (64)."""
    if len(argv) != 2 or argv[0] != "owner":
        print("usage: _open_flow.py owner <flowdir>", file=sys.stderr)
        return 64
    record_owner(Path(argv[1]), os.getcwd(), keep_recorded_cwd=True)
    return 0
