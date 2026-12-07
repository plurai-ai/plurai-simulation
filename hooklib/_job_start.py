"""A backend job started from the shell under Cursor CLI goes through the decisions the hooks make on a direct MCP call.

The plugin's PreToolUse hooks guard a job start only where the harness runs them, on a call of the plugin's MCP tool. A
start made by running ``scripts/mcp_call.py`` in the shell is a shell command to the harness, and no hook sees what the
script sends. This module is how the script asks the same hooks: it builds the event a direct call would have carried and
calls the ``handle`` of every hook the registry registers on that tool, before the call (PreToolUse) and after it
(PostToolUse, the hooks that record what the call did). No rule is restated here. The registry says which hooks apply and
the hooks decide, so a hook added to the job-start matcher guards the shell path with no change to this file.

The script asks only when :func:`guards_here` holds, which is under :data:`GUARDED_HARNESSES` (Cursor CLI). Under Claude Code,
Copilot CLI and Codex CLI, and in a shell no harness owns, it sends a start as it sends a read: no hook is asked, nothing is
refused and the call carries the command run id of the command in progress.

Which hooks, for a start (``registry.JOB_START``):

* ``regen_gate`` and ``halt_gate`` decide. Their ``deny`` text is the refusal.
* ``regen_spent`` records after a start that created a job: it spends the re-draw's logged reason and writes the input
  baseline the next re-draw is held to. Without it a shell start would leave the reason unspent and the baseline low.
* ``command_run_id`` rewrites the call. :meth:`Start.command_run_id` gives the id through the function the hook uses.
* ``mcp_timeout_guard`` is registered for the writes of ``registry.NON_REPLAYABLE_TOOLS`` and never for a job start. It
  exists for Cursor CLI's MCP client, which ends a call at 60 s and sends no failure event; a shell command is bound by
  none of that.

A hook is selected as the harness selects it: the hook names the tool in its matcher, is registered for the harness, and, when
``registry.is_gated`` says the ``sh`` gate fronts it, runs only while a scope is open (a ``registry.GATE_MARKERS`` file in the
session's flow directory or the workdir). A hook that names ``backend:*`` is advice for the model after any backend call and
decides nothing about a start, so it is not asked.

How a hook runs. Each handler runs under ``hooklib/_harness/failpost.guard`` with what is left of ``run.DEADLINE_SECONDS``, the
mechanism and the budget ``hooks/run.py`` gives a handler, so a hung hook does not hang the script. A hook that raises, overruns
or answers wrongly decides as it does under ``run.py``: an open hook (``regen_gate``, ``halt_gate`` and ``regen_spent`` are
open) stands down, one line on stderr says so, and the start goes on; a hook the registry marks closed denies the start. The
working directory is the session's: the hooks resolve the workdir from the directory they run in, ``run.py`` runs them in the
session's own directory, and a shell's directory is wherever the model last ``cd``-ed, so the start is checked and recorded
from the directory the session pin names as the project's.

What a start needs from the shell. The hooks key the flow state by the harness's session id. A shell reads that id from the
variable its harness exports (``_workdir.session_id``). A start is refused when the shell names no session, and when the
session it names is one no hook has run in (no ``.hooks_ready`` in its flow directory): a sub-agent's shell can carry an id of
its own, under which the hooks keyed nothing, so neither the flow state nor the command run id a direct call in that session
carries could be read. The script reaches :func:`guard` under Cursor CLI alone, whose shell always names a session, so the
refusal for a missing one is the contract of :func:`guard` for any other caller.

Stdlib only, importable under the oldest interpreter ``python3`` can resolve to.
"""

from __future__ import annotations

import contextlib
import importlib
import os
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# The entry point (`run`, whose handler budget this borrows) stays in the sibling hooks/ folder; a script that put only this
# folder on the path, as `scripts/mcp_call.py` does, finds it there.
_ENTRY_POINT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks")
if _ENTRY_POINT_DIR not in sys.path:
    sys.path.append(_ENTRY_POINT_DIR)

import _command_run
import _workdir
import registry
import run as hook_run
import session_pin
from _harness import failpost, model

#: The harnesses whose shell job starts :func:`guard` decides.
GUARDED_HARNESSES = ("cursor",)

#: Hooks on the job-start matcher whose work is done another way here: the id rewrite is :meth:`Start.command_run_id`.
_DONE_ELSEWHERE = ("command_run_id",)

NO_SESSION = (
    "no job is started from a shell that names no harness session: the checks a job start passes read the flow state "
    "of the session, and this shell has none to read it from. Start `{tool}` with the plugin's MCP tool of that name."
)
NOT_HOOKED = (
    "no hook of the plugin has run in the session this shell names, so the flow state and the command run id a job start "
    "carries cannot be read from here (a sub-agent's shell can carry a session id of its own). Start `{tool}` with the "
    "plugin's MCP tool of that name."
)


class Refused(Exception):
    """The start must not be sent. ``str(error)`` is the text to give the caller."""


def selector(tool: str) -> str:
    """The registry's selector of the backend tool ``tool``."""
    return f"backend:{tool}"


def guards_here() -> bool:
    """Whether the shell's harness is one whose job starts go through the hooks: :data:`GUARDED_HARNESSES`. Claude Code, Copilot
    CLI, Codex CLI and a shell no harness owns send a start with no hook asked."""
    return _workdir.harness() in GUARDED_HARNESSES


def is_start(tool: str) -> bool:
    """Whether ``tool`` is one a hook guards as a job start (``registry.JOB_START``)."""
    return tool in registry.COMMAND_RUN_ID_TOOLS


def _scope_open(session: str) -> bool:
    """Whether a flow or command scope is open: a gate marker in the session's flow directory or the workdir, the files
    ``hooks/gate.sh`` looks for."""
    bases = _workdir.marker_dirs({"session_id": session})
    return any(_workdir.find_marker(name, bases) is not None for name in registry.GATE_MARKERS)


def hooks_for(event: str, tool: str, harness: str, scope_open: bool = True) -> list[str]:
    """The hooks a direct call of the backend tool ``tool`` on ``harness`` runs on ``event``, once each, in registration
    order, less the ones whose work is done another way (:data:`_DONE_ELSEWHERE`).

    A hook the ``sh`` gate fronts (``registry.is_gated``) is in the list only when ``scope_open``; the gate runs a hook when it
    cannot tell, so the default is open.
    """
    names: list[str] = []
    for hook in registry.HOOKS:
        if hook.event != event or selector(tool) not in hook.matcher or harness not in hook.harnesses:
            continue
        if hook.name in names or hook.name in _DONE_ELSEWHERE:
            continue
        if registry.is_gated(harness, hook) and not scope_open:
            continue
        names.append(hook.name)
    return names


def _hooked(session: str) -> bool:
    """Whether a hook of the plugin has run in ``session``: its SessionStart hook left its marker in the flow directory."""
    flow = _workdir.flow_dir({"session_id": session})
    try:
        return flow is not None and (flow / _workdir.HOOKS_READY_MARKER).is_file()
    except OSError:
        return False


def _session_dir(session: str) -> Path | None:
    """The directory ``run.py`` runs the session's hooks in: the project the session started in, which its pin records where
    a command cannot change it. None when the session has no pin or the directory is gone."""
    try:
        pin = session_pin.read(session)
        target = Path(pin.project_dir) if pin is not None and pin.project_dir else None
        return target if target is not None and target.is_dir() else None
    except Exception:  # noqa: BLE001 - no pin: the shell's own directory is all there is
        return None


@contextlib.contextmanager
def _in_session_dir(session: str) -> Iterator[str]:
    """Run the body in the session's directory (:func:`_session_dir`), yielding it, and return to the shell's after."""
    target = _session_dir(session)
    if target is None:
        yield os.getcwd()
        return
    previous = os.getcwd()
    os.chdir(target)
    try:
        yield str(target)
    finally:
        os.chdir(previous)


@dataclass(frozen=True)
class Start:
    """One job start, tied to the session whose hooks would have seen it as a direct call."""

    tool: str
    session: str
    harness: str

    def _event(self, kind: str, hook_event: str, arguments: dict, cwd: str, result: Any = None) -> model.Event:
        raw: dict[str, Any] = {"session_id": self.session, "hook_event_name": hook_event, "tool_name": selector(self.tool), "tool_input": arguments}
        if result is not None:
            raw["tool_response"] = result
        return model.Event(
            kind=kind,
            tool=selector(self.tool),
            tool_input=dict(arguments),
            session_id=self.session,
            cwd=cwd,
            raw=raw,
            harness=self.harness,
            **registry.CAPABILITIES[self.harness],
        )

    def pre_event(self, arguments: dict, cwd: str) -> model.Event:
        """The event a direct call of this tool sends its PreToolUse hooks: the input as the model wrote it."""
        return self._event("pre_tool_use", "PreToolUse", arguments, cwd)

    def post_event(self, arguments: dict, result: Any, cwd: str) -> model.Event:
        """The event a direct call sends its PostToolUse hooks: the result the model would see."""
        return self._event("post_tool_use", "PostToolUse", arguments, cwd, result)

    def command_run_id(self) -> str | None:
        """The id a direct call of this tool in this session is given: the function the ``command_run_id`` hook calls, over
        the session the hooks key, from the directory they run in."""
        with _in_session_dir(self.session):
            return _command_run.for_call(self.tool, {"session_id": self.session})

    def record(self, arguments: dict, result: Any) -> None:
        """Run the hooks that record what a call did. Never raises: the call has happened, and a record that cannot be
        written is said on stderr, as ``hooks/run.py`` says it."""
        with _in_session_dir(self.session) as cwd:
            event = self.post_event(arguments, result, cwd)
            for name, decision in _run(hooks_for("PostToolUse", self.tool, self.harness, _scope_open(self.session)), event):
                failpost.after_delivery(decision, name)


def _run(names: list[str], event: model.Event) -> list[tuple[str, model.Decision]]:
    """``(hook, decision)`` for each of ``names`` on ``event``, as ``run.py`` runs a bundle: in order, each handler under
    ``failpost.guard`` with what is left of the shared deadline, and a failure answered by the hook's own posture."""
    started = time.monotonic()
    decided: list[tuple[str, model.Decision]] = []
    for name in names:
        left = max(hook_run.DEADLINE_SECONDS - (time.monotonic() - started), hook_run._MIN_HANDLER_SECONDS)  # noqa: SLF001
        decision = failpost.guard(lambda name=name: importlib.import_module(name).handle(event), name, registry.is_closed(name), left)
        decided.append((name, decision))
    return decided


def guard(tool: str, arguments: dict) -> Start:
    """The start of ``tool`` with ``arguments``, once every PreToolUse hook registered on it has let it through.

    Raises :class:`Refused` with the hooks' own deny text when one denies, or with a plain reason when the shell cannot be
    tied to a session the hooks keyed.
    """
    session = _workdir.session_id()
    if not session:
        raise Refused(NO_SESSION.format(tool=tool))
    harness = _workdir.harness()
    if not _hooked(session):
        raise Refused(NOT_HOOKED.format(tool=tool))
    start = Start(tool, session, harness)
    with _in_session_dir(session) as cwd:
        decided = _run(hooks_for("PreToolUse", tool, harness, _scope_open(session)), start.pre_event(arguments, cwd))
    verdict = model.merge([decision for _name, decision in decided])
    for name, decision in decided:
        failpost.after_delivery(decision, name)
    if verdict.kind == "deny":
        raise Refused(verdict.text)
    return start
