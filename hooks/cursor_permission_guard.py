"""Cursor CLI: a file edit never changes the session's own permissions.

Cursor CLI keeps its shell allowlist and its other permission settings in two files: ``cli-config.json`` in its config folder
(``$CURSOR_CONFIG_DIR``, else ``~/.cursor``) and, per project, ``.cursor/cli.json``. A model whose shell command is refused
can write to either file to widen what it may run. Which commands a session may run is the person's decision, made when the
session starts (``--force`` for a headless run, Run Everything or an allowlist entry in an interactive one), so the plugin
refuses the edit and tells the model to stop on one line naming the setting.

Cursor CLI sends ``preToolUse`` for every file edit, interactive or under ``-p``, with and without ``--force``. A ``StrReplace``
reaches a hook as ``Write`` with the whole new file, a removal as ``Delete``, and both carry the file in ``tool_input.file_path``
(``registry.TOOLS["write"]`` lists the names a release may report). The hook denies a call whose file is

* the config folder's ``cli-config.json``, or
* any ``.cursor/cli.json`` under a workspace root; with no workspace root in the payload, any absolute path that ends in
  ``.cursor/cli.json``.

The hook catches an edit that names the permission file by its own path. ``~`` is expanded, a relative path is read against the
first workspace root, names are compared without regard to case (the file systems Cursor CLI runs on may not tell ``CLI.JSON``
from ``cli.json``), and the symlinks of that path are resolved. The ``permissions`` entry of ``hooks/gate.sh`` starts the hook
for an edit whose input names ``cli.json`` or ``cli-config.json`` and for no other, in every session, flow or not, so an alias
under another name (a symlink made through the shell) never reaches it. That alias needs a shell command, and a shell command
that writes these files is outside the hook like every shell write: no guard of the plugin parses a shell's writes, and Cursor
CLI refuses an edit of its own permission files itself. The hook gives the model the reason and the stop.

Closed (the registry's posture): the matcher and the gate select only an edit that names a permission file, in every session,
whatever scope is open and whatever the working directory (its command does not even change into the project), so a crash of the
hook affects no other edit, and an edit it cannot judge is refused: one with no usable ``file_path`` (missing, empty or not a
string) and one with a relative path and no workspace root to read it against. The hook file marks the entry ``failClosed``, so
Cursor CLI refuses the edit as well when the hook crashes, times out or answers wrongly.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from _harness.model import Decision, Event

GLOBAL_FILE = "cli-config.json"
PROJECT_FILE = "cli.json"

MESSAGE = (
    "plurai: this edit would change Cursor CLI's own permissions, and which commands a session may run is the person's choice. "
    "Do not edit `cli-config.json` or `.cursor/cli.json`, by this tool or another. Do not retry, and do not look for another "
    "way to run the command. Stop and say one line that names the setting the person changes: start the run again with "
    "`--force` for a headless run, or choose Run Everything or add the command to the allowlist in an interactive session."
)


UNJUDGEABLE = (
    "plurai: this edit names a Cursor CLI permission file in a way the plugin cannot read ({why}), and which commands a "
    "session may run is the person's choice. Do not retry the edit, and do not look for another way to change "
    "`cli-config.json` or `.cursor/cli.json`. Stop and say one line that names the setting the person changes: start the run "
    "again with `--force` for a headless run, or choose Run Everything or add the command to the allowlist in an "
    "interactive session."
)
NO_FILE = "it carries no file path"
NO_ROOT = "its path is relative and the call names no workspace folder to read it against"


def _folded(path: str) -> str:
    return path.casefold()


def _global_files() -> list[str]:
    """The config folder's ``cli-config.json`` for the folder Cursor CLI was told to use and for ``~/.cursor``."""
    folders = [Path.home() / ".cursor"]
    configured = os.environ.get("CURSOR_CONFIG_DIR")
    if configured:
        folders.append(Path(configured))
    return [str(folder / GLOBAL_FILE) for folder in folders]


def _under(path: str, root: str) -> bool:
    return bool(root) and (path == root or path.startswith(root.rstrip(os.sep) + os.sep))


def _roots(event: Event) -> list[str]:
    roots = event.raw.get("workspace_roots")
    return [root for root in roots if isinstance(root, str) and root] if isinstance(roots, list) else []


def _spellings(path: str) -> list[str]:
    """``path`` as written (normalised) and with its symlinks followed, case folded."""
    return [_folded(os.path.normpath(path)), _folded(os.path.realpath(path))]


def unjudgeable(event: Event) -> str | None:
    """Why the call's file cannot be read, or None when it can: no usable ``file_path``, or a relative one with no workspace
    root to read it against."""
    named = event.tool_input.get("file_path")
    if not isinstance(named, str) or not named:
        return NO_FILE
    if not os.path.isabs(os.path.expanduser(named)) and not _roots(event):
        return NO_ROOT
    return None


def is_permission_file(event: Event) -> bool:
    """Whether the call's file is a Cursor CLI permission file. False for a call :func:`unjudgeable` describes."""
    named = event.tool_input.get("file_path")
    if unjudgeable(event) is not None:
        return False
    roots = _roots(event)
    named = os.path.expanduser(named)
    if not os.path.isabs(named):
        named = os.path.join(roots[0], named)
    spellings = _spellings(named)
    globals_ = {spelling for target in _global_files() for spelling in _spellings(target)}
    if any(spelling in globals_ for spelling in spellings):
        return True
    root_spellings = [spelling for root in roots for spelling in _spellings(root)]
    for spelling in spellings:
        parts = spelling.replace("\\", "/").split("/")
        if tuple(parts[-2:]) == (".cursor", PROJECT_FILE) and (
            not roots or any(_under(spelling, root) for root in root_spellings)
        ):
            return True
    return False


def handle(event: Event) -> Decision:
    """Deny an edit of a Cursor CLI permission file, and an edit whose file cannot be read; leave every other call alone."""
    from _harness import model

    if event.kind != "pre_tool_use" or event.tool != "write":
        return model.none()
    why = unjudgeable(event)
    if why is not None:
        return model.deny(UNJUDGEABLE.format(why=why))
    return model.deny(MESSAGE) if is_permission_file(event) else model.none()
