"""The part of a file in the agent's repository that the plugin wrote, told from the part the customer owns.

The plugin keeps its own marks out of the customer's agent inputs: ``.gitignore`` (a managed block), ``.claude/settings.local.json``
(the session's grants) and the Cursor CLI hook file. The first two are skipped whole. The hook file is the customer's file that the
plugin adds to: Cursor CLI's TUI runs a plugin's ``beforeSubmitPrompt`` and ``stop`` hooks only when a hook file has an entry for
the event, and ``hooklib/cursor_hook_file.py`` adds a no-op ``true`` entry for each. Only those entries are the plugin's. A hook file
that holds nothing else is the plugin's alone; a customer's own entries stay in the agent's inputs.

The test is the entry's content, ``{"command": "true"}`` under ``beforeSubmitPrompt`` or ``stop``, not a record of what the writer
added: that record is swept at session end, so it cannot be read when a digest or an inventory is built. The one case it
misreads is a customer's own entry that is byte for byte that no-op under one of those two events; it is dropped from the digest
and the inventory like the plugin's.
The no-op runs nothing, so no behaviour of the customer's agent goes unhashed.

Stdlib only; Python 3.9 floor (``bench_manifest`` and ``agent_inventory`` import it under a bare interpreter).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Optional

#: The hook file's path under a workspace, with forward slashes.
CURSOR_HOOK_FILE = ".cursor/hooks.json"

#: The events the writer adds an entry for, and the entry it adds (``hooklib/cursor_hook_file.py`` ``EVENTS`` and ``NO_OP``). Spelled
#: here because the writer lives under ``hooks/``, which a bare script interpreter does not import; a test pins both.
_WRITER_EVENTS = ("beforeSubmitPrompt", "stop")
_WRITER_ENTRY = {"command": "true"}


def is_hook_file(rel: str) -> bool:
    """Whether ``rel`` (a path with either separator) is a Cursor CLI workspace hook file, at the top or inside a sub-tree."""
    parts = rel.replace("\\", "/").split("/")
    return parts[-2:] == [".cursor", "hooks.json"]


def customer_part(text: str) -> Optional[str]:
    """The hook file's content without the writer's entries, as one canonical string, or None when nothing else is left.

    A file that is not a JSON object is the customer's as it is. Layout and key order do not matter: the writer rewrites a file
    it adds to with two-space indentation."""
    try:
        loaded: Any = json.loads(text)
    except ValueError:
        return text
    if not isinstance(loaded, dict):
        return text
    kept: dict[str, Any] = {key: value for key, value in loaded.items() if key != "hooks"}
    hooks = loaded.get("hooks")
    if isinstance(hooks, dict):
        left: dict[str, Any] = {}
        for event, entries in hooks.items():
            if event in _WRITER_EVENTS and isinstance(entries, list):
                entries = [entry for entry in entries if entry != _WRITER_ENTRY]
                if not entries:
                    continue
            left[event] = entries
        if left:
            kept["hooks"] = left
    elif "hooks" in loaded:
        kept["hooks"] = hooks
    if set(kept) <= {"version"}:
        return None
    return json.dumps(kept, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _read(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def holds_only_the_writers_entries(root: Path, rel: str) -> bool:
    """Whether the hook file ``rel`` under ``root`` holds nothing the customer wrote. An unreadable file is the customer's."""
    text = _read(root / rel)
    return text is not None and customer_part(text) is None


def _committed(root: Path, rel: str) -> Optional[str]:
    """The text of ``rel`` at HEAD, or None when HEAD has no such file or git cannot say."""
    try:
        done = subprocess.run(["git", "-C", str(root), "show", f"HEAD:{rel}"], capture_output=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


def differs_from_head_only_by_the_writers_entries(root: Path, rel: str) -> bool:
    """Whether the tracked hook file ``rel`` under ``root`` is, but for the writer's entries, what HEAD holds.

    A file HEAD does not hold has nothing to differ from: the question there is :func:`holds_only_the_writers_entries`."""
    head = _committed(root, rel)
    now = _read(root / rel)
    return head is not None and now is not None and customer_part(head) == customer_part(now)


def is_plugins_edit(root: Path, rel: str, *, in_work_tree: bool) -> bool:
    """Whether the change to ``rel`` under ``root`` is the plugin's own entries in the Cursor CLI hook file.

    True for a hook file that holds only the writer's entries, and, with ``in_work_tree`` (the file is a change in the work
    tree, not in a commit), for one that differs from HEAD only by them. A customer's own entries are a change like any other."""
    return is_hook_file(rel) and (
        holds_only_the_writers_entries(root, rel)
        or (in_work_tree and differs_from_head_only_by_the_writers_entries(root, rel))
    )
