"""SessionStart on Cursor CLI: give the workspace's hook file the entries the TUI needs before it runs a plugin's turn-end hooks.

Cursor CLI's TUI starts a plugin's ``beforeSubmitPrompt`` and ``stop`` hooks only when the user's ``~/.cursor/hooks.json`` or
the workspace's ``.cursor/hooks.json`` has an entry for the event: the plugin's own entries do not count. Each event is
tested on its own list, so no other event's entry stands in for these two. Without them the prompt record, the gate answers
and the report guard never run. This hook adds a no-op entry (``true``) for each of the two events to the workspace's file
when the file has none for that event, so the next session in the workspace runs them.

Cursor CLI reads its hook files once, when the session starts and before this hook runs, so the session that writes the
entries runs without them. The hook records what it did in the session's flow directory (``RECORD``, JSON: ``state`` is
``wrote``, ``unparseable``, ``unloadable`` or ``unwritable``, ``file`` names the workspace's hook file, and on ``wrote`` ``added``
lists the events the hook added), and Step 0 reads it (``hooklib/_readiness.py``): a session whose ``stop`` entry the hook added is
told once that its turn-end check is off, and a file the hook cannot use is a named refusal that shows the lines to add.

Cursor CLI drops a whole hook file whose ``version`` is not an integer of at least 1. A file with entries and no usable
``version`` is therefore left as it is and recorded as ``unloadable``: adding to it turns nothing on, and adding the key would
turn on every entry the user wrote there without asking. A file with no entries and no ``version`` gets ``"version": 1``.

The hook writes only for Cursor CLI's own TUI session, and not on native Windows (outside the adapter; ``true`` is a POSIX
command). A payload whose ``cursor_version`` is not Cursor CLI's date stamp (the editor sends a semantic version), a background
agent, and a declared headless run (``PLURAI_SIM_NONINTERACTIVE`` or ``workspace.run_driver``) need no file, and writing one
would leave a checkout dirty.

The workspace is the user's repository, so the hook only adds. It never removes or changes an entry or another key, it
leaves a file that is not a JSON object of the expected shape untouched, and it replaces the file in one step (a temporary
file in the same folder, then a rename), so a reader never sees half a file. It never follows a link below the workspace
root: a repository's ``.cursor`` or ``hooks.json`` that is a link, or ``hooks.json`` that is not a regular file, is a file
the hook cannot use. Where the platform opens a folder by descriptor, the checks and the write go through one open handle of
``.cursor``, so a link swapped in between them is not followed either. The user's home directory is not a workspace: its
``.cursor/hooks.json`` is the user's own global file, which the plugin does not edit. Two sessions that start together can
drop a hook saved between the read and the rename; the loss is accepted.

The same hook records the Cursor CLI build the start payload names (``BUILD_RECORD``) for a session of Cursor CLI whether or not
it writes a hook file, and Step 0 warns once when that build is not ``MEASURED_BUILD``.

Registered open and best-effort: any failure leaves the file as it was and the session going. Stdlib only, importable under
the oldest interpreter ``python3`` can resolve to (``hooklib/_hookfail.py`` explains the floor).
"""

from __future__ import annotations

import enum
import json
import os
import re
import stat
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Tuple

import _platform
import _plugin_roots

if TYPE_CHECKING:
    from _harness.model import Decision, Event

#: The events whose entries the TUI counts, in the order they are added.
EVENTS = ("beforeSubmitPrompt", "stop")

#: The entry the hook adds: it runs nothing that matters, and its presence is what the TUI tests. ``true`` is a POSIX command.
NO_OP = {"command": "true"}

#: In the session's flow directory, swept with the session's other markers (``flow_cleanup``).
RECORD = ".cursor_hook_file"

_FILE = "hooks.json"
_FOLDER = ".cursor"


class State(str, enum.Enum):
    """What the hook did to a workspace's hook file. The value is the word the flow-dir record holds."""

    WROTE = "wrote"
    UNPARSEABLE = "unparseable"
    UNLOADABLE = "unloadable"
    UNWRITABLE = "unwritable"


class Outcome(NamedTuple):
    """What ``ensure`` did: ``state`` is None when every event already had an entry, ``added`` lists the events it gave one, and
    ``note`` says in plain words why a workspace was refused where the state alone does not (``HOME_NOTE``)."""

    state: Optional[State]
    added: Tuple[str, ...] = ()
    note: str = ""


class Record(NamedTuple):
    """What a session's start hook recorded: ``state`` is None when it recorded nothing readable, ``file`` names the workspace's
    hook file, ``added`` the events the hook added (every event for a record that names none)."""

    state: Optional[State]
    file: str
    added: Tuple[str, ...] = EVENTS


def hook_file(workspace: Path) -> Path:
    return workspace / _FOLDER / _FILE


def lines_to_add() -> str:
    """The entries a user adds by hand, as lines of the file's ``hooks`` object."""
    return ", ".join(f'"{event}": [{json.dumps(NO_OP)}]' for event in EVENTS)


#: Why the user's home directory is not written: its ``.cursor/hooks.json`` is the user's own global file.
HOME_NOTE = "is your home directory, whose .cursor/hooks.json is your own global file"

#: Why native Windows is not written: the no-op entry ``true`` is a POSIX command, and the adapter does not cover Windows.
WINDOWS_NOTE = "The plugin writes no workspace hook file on Windows."


def unsupported_platform() -> str:
    """``WINDOWS_NOTE`` on a platform the writer skips, else ``""``. The one place the platform rule lives."""
    return WINDOWS_NOTE if _platform.WINDOWS else ""


class _Unusable(Exception):
    """The file exists and is not one the hook can extend or read; ``state`` is the record's word for why."""

    def __init__(self, state: State, note: str = "") -> None:
        super().__init__(state.value)
        self.state = state
        self.note = note


#: ``O_NOFOLLOW`` and ``O_DIRECTORY`` exist where a folder can be opened by descriptor (not on Windows).
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_BY_DESCRIPTOR = bool(
    hasattr(os, "O_DIRECTORY") and _NOFOLLOW and os.open in os.supports_dir_fd and os.replace in os.supports_dir_fd and os.unlink in os.supports_dir_fd
)


class _Folder:
    """The workspace's ``.cursor`` folder: names are opened, replaced and removed inside it, by descriptor where the platform can."""

    def __init__(self, path: str, descriptor: Optional[int]) -> None:
        self.path = path
        self.descriptor = descriptor

    def _dir_fd(self) -> Dict[str, Any]:
        return {"dir_fd": self.descriptor} if self.descriptor is not None else {}

    def _at(self, name: str) -> str:
        return name if self.descriptor is not None else os.path.join(self.path, name)

    def open(self, name: str, flags: int, mode: int = 0o666) -> int:
        return os.open(self._at(name), flags | _NOFOLLOW, mode, **self._dir_fd())

    def replace(self, source: str, target: str) -> None:
        if self.descriptor is not None:
            os.replace(source, target, src_dir_fd=self.descriptor, dst_dir_fd=self.descriptor)
        else:
            os.replace(self._at(source), self._at(target))

    def unlink(self, name: str) -> None:
        os.unlink(self._at(name), **self._dir_fd())

    def close(self) -> None:
        if self.descriptor is not None:
            os.close(self.descriptor)


def _home() -> str:
    return os.path.realpath(os.path.expanduser("~"))


def _lstat_mode(path: str) -> Optional[int]:
    try:
        return os.lstat(path).st_mode
    except FileNotFoundError:
        return None


def _open_folder(workspace: Path) -> _Folder:
    """The workspace's ``.cursor`` folder, made when absent, or ``_Unusable``.

    A repository can carry a link as ``.cursor`` or as ``hooks.json``, and the plugin must not write wherever it leads (the
    user's own hook file, any file the user can write). The workspace root is the user's own path and is resolved; below it no
    link is followed: ``.cursor`` has to be a real folder inside the resolved root, and ``hooks.json`` a regular file or absent.
    """
    root = os.path.realpath(str(workspace))
    if root == _home():
        raise _Unusable(State.UNWRITABLE, HOME_NOTE)
    folder = os.path.join(root, _FOLDER)
    try:
        if _BY_DESCRIPTOR:
            base = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                try:
                    os.mkdir(_FOLDER, dir_fd=base)
                except FileExistsError:
                    pass
                return _Folder(folder, os.open(_FOLDER, os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW, dir_fd=base))
            finally:
                os.close(base)
        mode = _lstat_mode(folder)
        if mode is None:
            os.mkdir(folder)
            mode = _lstat_mode(folder)
        if mode is None or not stat.S_ISDIR(mode) or os.path.commonpath([os.path.realpath(folder), root]) != root:
            raise _Unusable(State.UNWRITABLE)
        return _Folder(folder, None)
    except OSError as exc:
        raise _Unusable(State.UNWRITABLE) from exc


def _read(folder: _Folder) -> Tuple[Dict[str, Any], int]:
    """The file's content as an object (``{}`` for no file) and its mode. Raises ``_Unusable`` for a file that is not a regular
    file or cannot be read, and for anything that is not an object whose ``hooks`` is an object whose entries for ``EVENTS`` are
    lists."""
    try:
        descriptor = folder.open(_FILE, os.O_RDONLY)
    except FileNotFoundError:
        return {}, 0o644
    except OSError as exc:
        raise _Unusable(State.UNWRITABLE) from exc
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise _Unusable(State.UNWRITABLE)
        try:
            content = json.loads(handle.read().decode("utf-8"))
        except (ValueError, OSError) as exc:  # a UnicodeDecodeError is a ValueError
            raise _Unusable(State.UNPARSEABLE) from exc
    hooks = content.get("hooks", {}) if isinstance(content, dict) else None
    if not isinstance(hooks, dict) or any(not isinstance(hooks.get(event, []), list) for event in EVENTS):
        raise _Unusable(State.UNPARSEABLE)
    return content, stat.S_IMODE(info.st_mode)


def _replace(folder: _Folder, content: Dict[str, Any], mode: int) -> None:
    """Write ``content`` over the file in one step: a temporary file in the same folder, flushed to disk, then a rename. The file
    keeps the mode of the one it replaces. The layout is the writer's (two-space indentation); keys keep their order."""
    name = f".hooks.{os.urandom(6).hex()}.tmp"
    descriptor = folder.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as out:
            out.write((json.dumps(content, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            out.flush()
            if hasattr(os, "fchmod"):
                os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
        folder.replace(name, _FILE)
    except BaseException:
        try:
            folder.unlink(name)
        except OSError:
            pass
        raise


def _usable_version(value: Any) -> bool:
    """Whether Cursor CLI reads a file with this ``version``: a number that ``Number.isInteger`` accepts (``1`` and ``1.0``) and
    that is at least 1. A boolean is not a number there."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return (value.is_integer() if isinstance(value, float) else True) and value >= 1


def _has_entries(hooks: Dict[str, Any]) -> bool:
    """Whether the file holds anything under ``hooks``, well-formed or not: giving such a file a ``version`` could switch on
    entries the user wrote (or half-wrote) without asking."""
    return any(bool(value) for value in hooks.values())


def ensure(workspace: Path) -> Outcome:
    """Give ``workspace``'s hook file an entry for each event of ``EVENTS`` that has none.

    ``Outcome.state`` is ``WROTE`` when it wrote the file (``added`` names the events), ``UNPARSEABLE``, ``UNLOADABLE`` or
    ``UNWRITABLE`` for a file it cannot use (a link or a folder where the file or ``.cursor`` belongs, the user's home, a folder
    it cannot write, a file with entries and no usable ``version``), and None when every event already had an entry."""
    try:
        folder = _open_folder(workspace)
    except _Unusable as unusable:
        return Outcome(unusable.state, note=unusable.note)
    try:
        content, mode = _read(folder)
        content = content or {"version": 1}
        hooks = content.setdefault("hooks", {})
        # A missing key is ours to add only where no entry of the user's would come alive with it.
        loadable = _usable_version(content["version"]) if "version" in content else not _has_entries(hooks)
        if not loadable:
            return Outcome(State.UNLOADABLE)
        missing = [event for event in EVENTS if not hooks.get(event)]
        if not missing:
            return Outcome(None)
        for event in missing:
            hooks[event] = list(hooks.get(event) or []) + [dict(NO_OP)]
        content.setdefault("version", 1)
        _replace(folder, content, mode)
        return Outcome(State.WROTE, tuple(missing))
    except _Unusable as unusable:
        return Outcome(unusable.state, note=unusable.note)
    except OSError:
        return Outcome(State.UNWRITABLE)
    finally:
        folder.close()


def _record_path(flow_directory: Path) -> Path:
    return flow_directory / RECORD


def _remember(flow_directory: Path, workspace: Path, outcome: Outcome) -> None:
    """Record ``outcome`` for the session. No state (nothing to do) drops a record an earlier run of the session left, unless the
    record is recent: the copies of one run (a native install beside an imported copy) start together, and the second finds the
    entries the first wrote."""
    path = _record_path(flow_directory)
    try:
        if outcome.state is None:
            if path.exists() and time.time() - path.stat().st_mtime > _plugin_roots.RECENT_SECONDS:
                path.unlink()
            return
        flow_directory.mkdir(parents=True, exist_ok=True)
        record: Dict[str, Any] = {"state": outcome.state.value, "file": str(hook_file(workspace))}
        if outcome.state is State.WROTE:
            record["added"] = list(outcome.added)
        path.write_text(json.dumps(record), encoding="utf-8")
    except OSError:
        pass


def read_record(flow_directory: Path) -> Record:
    """What the session's start hook recorded, ``Record(None, "")`` when it recorded nothing readable."""
    try:
        data = json.loads(_record_path(flow_directory).read_text(encoding="utf-8"))
        added = data.get("added")
        names = tuple(str(name) for name in added) if isinstance(added, list) else EVENTS
        return Record(State(str(data.get("state", ""))), str(data.get("file", "")), names)
    except (OSError, ValueError, AttributeError):
        return Record(None, "")


#: Cursor CLI's version is its release date and a build id (``2026.11.22-e9042b2``); the editor's is a semantic version.
_DATE_STAMP = re.compile(r"\d{4}\.\d{1,2}\.\d{1,2}(-|$)")

#: The Cursor CLI build the plugin's behaviour was measured on. Step 0 (``hooklib/_readiness.py``) warns once in a session that runs
#: another build.
MEASURED_BUILD = "2026.11.22-e9042b2"

#: The session's flow-directory file that holds the build the start payload names, and the one Step 0 leaves once it has
#: said the build differs.
BUILD_RECORD = ".cursor_build"
BUILD_SAID = ".cursor_build_said"


def _record_build(directory: Path, event: Event) -> None:
    """Record the Cursor CLI build ``event`` names, for Step 0. A version that is not a Cursor CLI date stamp (the editor's, or none)
    records nothing."""
    raw = event.raw if isinstance(event.raw, dict) else {}
    version = raw.get("cursor_version")
    if not isinstance(version, str) or not _DATE_STAMP.match(version):
        return
    try:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / BUILD_RECORD).write_text(version, encoding="utf-8")
    except OSError:
        pass


def recorded_build(directory: Path) -> Optional[str]:
    """The build :func:`_record_build` recorded for the session, or None."""
    try:
        return (directory / BUILD_RECORD).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _truthy(value: Any) -> bool:
    """A flag as JSON can carry it: ``true``, ``1``, ``"true"``; not ``false``, ``0``, ``"false"`` or ``""``."""
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no")
    return bool(value)


def _needs_no_file(event: Event) -> bool:
    """Whether this session is not one the plugin writes for: native Windows, the editor, a background agent, or a declared
    headless run.

    Windows is outside the Cursor CLI adapter, and the no-op entry ``true`` is a POSIX command there is no program of that name
    to run, so the writer leaves the workspace and the flow directory as they are.

    A declaration that cannot be read counts as none (``_run_driver.declared_headless``): the file is written for a person who
    may be there."""
    if unsupported_platform():
        return True
    raw = event.raw if isinstance(event.raw, dict) else {}
    version = raw.get("cursor_version")
    if _truthy(raw.get("is_background_agent")) or (version is not None and not _DATE_STAMP.match(str(version))):
        return True
    try:
        import _run_driver
    except Exception:  # noqa: BLE001 - see above
        return False
    return _run_driver.declared_headless(dict(os.environ), start=Path(event.cwd))


def handle(event: Event) -> Decision:
    """Ensure the workspace's hook file and record the outcome for Step 0."""
    from _harness import model
    from _workdir import flow_dir

    workspace = Path(event.cwd) if event.cwd and os.path.isabs(event.cwd) else None
    directory = flow_dir({"session_id": event.session_id})
    if directory is not None and not unsupported_platform():
        _record_build(directory, event)
    if workspace is not None and workspace.is_dir() and directory is not None and not _needs_no_file(event):
        _remember(directory, workspace, ensure(workspace))
    return model.none()


class Prepared(NamedTuple):
    """What ``prepare`` answers: the exit code and what goes to stdout and to stderr (each empty or one line)."""

    code: int
    out: str = ""
    err: str = ""


def _not_written(outcome: Outcome, root: Path) -> str:
    """The one line for a workspace ``prepare`` left as it is: what is wrong and what the customer does."""
    file = hook_file(root)
    if outcome.note:
        return f"{root} {outcome.note}; run this in a project folder."
    if outcome.state is State.UNLOADABLE:
        return (
            f'{file} has entries and no usable "version", so Cursor CLI drops it and the plugin leaves it as it is. '
            'Set "version": 1 in it (that turns on every entry it holds) and run this again.'
        )
    if outcome.state is State.UNPARSEABLE:
        return (
            f"{file} cannot be read (comments or invalid JSON), so the plugin leaves it as it is. "
            f'Under "hooks" in it, add an entry for each event it lacks: {lines_to_add()}.'
        )
    return f'The plugin cannot write {file}. Under "hooks" in it, add: {lines_to_add()}.'


def prepare(workspace: str) -> Prepared:
    """Write ``workspace``'s hook file as the start hook would, before ``agent`` starts there.

    The result is what ``ensure`` leaves, so a customer's entries and the refusals (the home directory, a file the writer cannot
    use) are the start hook's. Nothing is recorded: the session's flow directory does not exist yet, and the start hook of the
    session that follows finds an entry for each event, adds none and records none, which Step 0 reads as a later session. A
    workspace that is not a directory is refused before anything is created."""
    if unsupported_platform():
        return Prepared(1, err=WINDOWS_NOTE)
    if not os.path.isdir(workspace):
        return Prepared(1, err=f"{workspace} is not a directory.")
    root = Path(os.path.realpath(workspace))
    outcome = ensure(root)
    if outcome.state is None:
        return Prepared(0, f"{hook_file(root)} already has an entry for {' and '.join(EVENTS)}; nothing written.")
    if outcome.state is State.WROTE:
        return Prepared(0, f"Wrote {hook_file(root)}: added {', '.join(outcome.added)}.")
    return Prepared(1, err=_not_written(outcome, root))


def main(argv: List[str]) -> int:
    """``python3 cursor_hook_file.py prepare <workspace>``."""
    if len(argv) != 2 or argv[0] != "prepare":
        sys.stderr.write("usage: python3 cursor_hook_file.py prepare <workspace>\n")
        return 2
    result = prepare(argv[1])
    for stream, text in ((sys.stdout, result.out), (sys.stderr, result.err)):
        if text:
            stream.write(text + "\n")
    return result.code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
