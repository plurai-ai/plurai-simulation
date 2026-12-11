#!/usr/bin/env python3
"""The one reader of the commits a workspace names.

    read_id.py scenarios|evals|env [--workdir DIR] [--absent TEXT]

Prints the commit sha of the kind, one line. Exit 1: no copy holds it (stderr names where it looked). Exit 2: a copy that is
not a full sha (a merge conflict included), a kind the folder holds only by id (see LINKING), or a usage error. `--workdir` defaults to `$WORKDIR`, else the resolver cascade, as
`write_id_file.py` does.

`--absent TEXT` is for a caller that works without the commit: when no copy holds it, TEXT is printed and the exit is 0. Only
that case is absent. A copy that is not a sha, and a kind held by id, still exit 2, so a caller never reads a conflict as "no commit". Callers bind the
sha as `SHA="$(read_id.py KIND)" || exit $?` (or `--absent`), never `2>/dev/null || …`, which hides the exit 2.

WHERE A COMMIT LIVES. A workspace names its env, scenario set and eval set by commit (`artifact_address.py` names the files and
keys). A named workspace holds its three shas in its manifest alone, so a workspace folder is read from its manifest. In
`plurai_sim/` the workspace folder `ci.yaml` names (`default` without one) is read first, then the root marker
(`plurai_sim/.scenario_sha`, `plurai_sim/.eval_sha`, `plurai_sim/.env_sha`), where the default workspace keeps them.

`ci.yaml` that does not parse counts as no `ci.yaml`: CI refuses it by name.

A copy that holds git conflict markers (`<<<<<<<` … `>>>>>>>`, what a merge leaves when two branches moved the same commit) is not
read: the reader exits 2 and says to resolve the merge conflict: pick a side, or edit again from the side that is kept.

Copies that disagree: the first one is printed, and a warning on stderr names every copy. The `/simulation-ci` readiness check
asks which commit the workspace should use and writes it into every copy.

LINKING. A workspace built before commits holds the id of each artifact in a marker (`.scenario_set_id`, `.eval_set_id`,
`.env_id`) or a manifest key. `held_id` reads those copies, in the order a workspace folder's marker, its manifest key, the root
marker, for `artifact_link.py ensure`, which hands each id to the backend once and replaces it with the commit it became. The env
has two more places: the world phase's id in `artifacts/suite_state.json` and the id in the mock URL (`.mock_service_url`), read
when no marker or manifest names one (`recorded_env_id`).

A reader of a commit that finds none for a kind the folder holds by id (`require_linked`) does not answer "absent": it exits 2 and
names `link_command`, the one command that links the folder, and writes nothing. `read_id.py` and `run_address.py` both go through
it, so no skill that reads an address sends a customer to build what exists.

The manifest key and `ci.yaml`'s `env` are top-level scalars: they are read with PyYAML when it imports and with a line
reader when it does not, so a skill snippet's bare `python3` runs this.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import artifact_address  # noqa: E402 - sibling script: the names of the sha files and keys

MANIFEST = 'plurai.env.yaml'
CI_YAML = 'ci.yaml'
DEFAULT_CI_ENV = 'default'

#: The marker file and the manifest key of the id a workspace holds for each kind in place of a commit, until `artifact_link.py ensure` links it.
ID_KINDS = {
    'scenarios': ('.scenario_set_id', 'scenario_set_id'),
    'evals': ('.eval_set_id', 'eval_set_id'),
    'env': ('.env_id', 'env_id'),
}
#: The kinds whose root marker copies the workspace folder's.
ROOT_COPY_KINDS = ('scenarios', 'evals')

#: What a backend id looks like; the writer validates with the same pattern.
ID_PATTERN = artifact_address.ID_PATTERN
_SCALAR = re.compile(r"""^(?P<key>[A-Za-z_][\w-]*):[ \t]*(?P<quote>['"]?)(?P<value>[^'"#\s]*)(?P=quote)[ \t]*(?:\#.*)?$""")


CONFLICT_ADVICE = 'resolve the merge conflict: pick a side, or edit again from the side that is kept'



def has_conflict_markers(text: str) -> bool:
    """Whether `text` holds an unresolved git merge conflict: an opening and a closing marker line."""
    lines = text.splitlines()
    return any(line.startswith('<<<<<<<') for line in lines) and any(line.startswith('>>>>>>>') for line in lines)


class ConflictError(Exception):
    """A marker or manifest holds git conflict markers; the message says how to resolve it."""


class UnlinkedError(ConflictError):
    """A kind the workspace holds only by id, from before commits. A ConflictError so every caller that stops on an unreadable copy stops on this too."""


class MalformedError(ConflictError):
    """A commit sha that is not a full sha. A ConflictError so every caller that stops on an unreadable copy stops on this too."""


class Copy(NamedTuple):
    """One file that holds an id: where (a path, or a manifest key and its path) and the value it holds."""

    where: str
    value: str


class Unparsed(Exception):
    """A YAML file PyYAML refuses."""


def scalars(text: str, keys: tuple[str, ...]) -> dict[str, str | None]:
    """The string under each top-level `key` of a YAML mapping, parsed once; None for a key or a string value that is missing.

    Raises `Unparsed` when PyYAML refuses the text. Without PyYAML a line reader finds the keys.
    """
    try:
        import yaml  # noqa: PLC0415 - optional: the line reader below covers an interpreter without it
    except ImportError:
        found: dict[str, str | None] = {}
        for line in text.splitlines():
            match = _SCALAR.match(line)
            if match and match['key'] in keys and match['key'] not in found:
                found[match['key']] = match['value'] or None
        return {key: found.get(key) for key in keys}
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise Unparsed from error
    mapping = document if isinstance(document, dict) else {}
    return {key: (mapping[key].strip() or None) if isinstance(mapping.get(key), str) else None for key in keys}


def _scalar(text: str, key: str) -> str | None:
    """The string under top-level `key` of a YAML mapping; None when the key or a string value is missing. Raises `Unparsed`."""
    return scalars(text, (key,))[key]


def has_manifest(env_dir: Path) -> bool:
    return (env_dir / MANIFEST).is_file()


def manifest_scalar(env_dir: Path, key: str) -> str | None:
    """The string under top-level `key` of the manifest in `env_dir`; None when there is no manifest, or it holds no such string.

    Raises `ConflictError` for a manifest with merge conflict markers and `MalformedError` for one that is not YAML, so a caller
    never builds an address from a copy it could not read.
    """
    path = env_dir / MANIFEST
    try:
        text = path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return None
    if has_conflict_markers(text):
        raise ConflictError(f'{path} has a merge conflict: {CONFLICT_ADVICE}.')
    try:
        return _scalar(text, key)
    except Unparsed as error:
        raise MalformedError(f'{path} is not valid YAML: restore it from git.') from error


def ci_env(sim: Path) -> str | None:
    """The env alias `ci.yaml` names (`default` when the key is absent); None when there is no `ci.yaml` that parses."""
    try:
        return _scalar((sim / CI_YAML).read_text(encoding='utf-8'), 'env') or DEFAULT_CI_ENV
    except (OSError, UnicodeDecodeError, Unparsed):
        return None


def ci_env_dir(sim: Path) -> Path:
    """The workspace folder CI reads in `sim` (`plurai_sim/`): the alias `ci.yaml` names, else `default`."""
    return sim / 'envs' / (ci_env(sim) or DEFAULT_CI_ENV)


def root_copies(env_dir: Path) -> bool:
    """Whether the root markers of `plurai_sim/` copy this workspace folder's: `ci.yaml` names it, or there is no `ci.yaml`."""
    alias = ci_env(env_dir.parent.parent)
    return alias is None or alias == env_dir.name


def is_env_dir(workdir: Path) -> bool:
    return workdir.parent.name == 'envs'


def _scan(workdir: Path, kinds: tuple[str, ...], *, ids: bool = False) -> tuple[dict[str, list[Copy]], list[str]]:
    """``({kind: copies}, conflicted)``: the readable copies of each kind in read order (see the module docstring) and the names of the
    files that hold merge conflict markers, which are not copies. With `ids`, the copies of the id an unlinked workspace holds.

    `ci.yaml` and the manifest are each read and parsed once, whatever the number of kinds.
    """
    names = {kind: (ID_KINDS if ids else artifact_address.SHA_KINDS)[kind] for kind in kinds}
    found: dict[str, list[Copy]] = {kind: [] for kind in kinds}
    conflicted: list[str] = []

    def read(path: Path, where: str) -> str | None:
        try:
            text = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            return None
        if has_conflict_markers(text):
            if where not in conflicted:
                conflicted.append(where)
            return None
        return text

    def from_marker(directory: Path, kind: str) -> None:
        marker = names[kind][0]
        text = read(directory / marker, str(directory / marker))
        value = next((line.strip() for line in text.splitlines() if line.strip()), None) if text is not None else None
        if value is not None:
            found[kind].append(Copy(str(directory / marker), value))

    def from_env_dir(env_dir: Path) -> None:
        if ids:
            for kind in kinds:
                from_marker(env_dir, kind)
        keys = tuple(key for _marker, key in names.values())
        # The manifest is read once; a conflict names the manifest by the key of each kind it would have held.
        path = env_dir / MANIFEST
        try:
            raw = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            return
        if has_conflict_markers(raw):
            for _marker, key in names.values():
                where = f'`{key}` in {path}'
                if where not in conflicted:
                    conflicted.append(where)
            return
        try:
            values = scalars(raw, keys)
        except Unparsed:
            return
        for kind, (_marker, key) in names.items():
            if (value := values[key]) is not None:
                found[kind].append(Copy(f'`{key}` in {path}', value))

    if is_env_dir(workdir):
        from_env_dir(workdir)
        if ids and root_copies(workdir):
            for kind in kinds:
                if kind in ROOT_COPY_KINDS:
                    from_marker(workdir.parent.parent, kind)
        return found, conflicted
    env_dir = ci_env_dir(workdir)
    if env_dir.is_dir():
        from_env_dir(env_dir)
    for kind in kinds:
        from_marker(workdir, kind)
    return found, conflicted


def scan(workdir: Path, kind: str, *, ids: bool = False) -> tuple[list[Copy], list[str]]:
    """``(copies, conflicted)`` for one `kind`; see `_scan`."""
    found, conflicted = _scan(workdir, (kind,), ids=ids)
    return found[kind], conflicted


def copies(workdir: Path, kind: str, *, ids: bool = False) -> list[Copy]:
    """Every copy of `kind`'s commit that the workdir's workspace reads, in read order (see the module docstring).

    Raises `ConflictError` when a copy holds merge conflict markers: reading around it would return another copy's commit as if it
    were the workspace's."""
    found, conflicted = scan(workdir, kind, ids=ids)
    if conflicted:
        raise ConflictError(f'{", ".join(conflicted)} has a merge conflict: {CONFLICT_ADVICE}.')
    return found


def _is_old_id(value: object) -> bool:
    """Whether `value` is an id from before commits: an id that is not a commit sha. A 40-hex value is a commit the suite recorded
    (the world phase stores the env commit under `ids.env`), never an id to hand to the backend."""
    return isinstance(value, str) and ID_PATTERN.match(value) is not None and artifact_address.SHA_PATTERN.match(value) is None


def recorded_env_id(workdir: Path) -> Copy | None:
    """The env id a 1.1 workspace recorded outside its markers and manifest: the world phase's id in `artifacts/suite_state.json`, else the
    mock URL (`/mock/<env id>/`). None when neither names one, and for a value that is a commit sha: the world phase of a workspace that
    holds commits records the env commit there. The markers and the manifest are read first by `held_ids`."""
    try:
        state = json.loads((workdir / 'artifacts' / 'suite_state.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        state = None
    ids = state.get('ids') if isinstance(state, dict) else None
    value = ids.get('env') if isinstance(ids, dict) else None
    if _is_old_id(value):
        return Copy(f'`ids.env` in {workdir / "artifacts" / "suite_state.json"}', value)
    mock = artifact_address.mock_id_of(artifact_address.read_mock_url(workdir))
    if _is_old_id(mock):
        return Copy(str(workdir / artifact_address.MOCK_URL_FILE), mock)
    return None


def held_ids(workdir: Path, kinds: tuple[str, ...] = artifact_address.KINDS, *, recorded: bool = False) -> dict[str, str | None]:
    """The id an unlinked workspace holds for each of `kinds`: the first copy, or None when there is none. Only the link and the readers that
    send a customer to it read them.

    With `recorded`, an env that no marker or manifest names takes the id `recorded_env_id` finds. `ci.yaml` and the manifest are parsed
    once for all kinds. Raises `ConflictError` for a copy with merge conflict markers and `MalformedError` for a value that is not an id, so
    no caller hands one to the backend."""
    found, conflicted = _scan(workdir, kinds, ids=True)
    if conflicted:
        raise ConflictError(f'{", ".join(conflicted)} has a merge conflict: {CONFLICT_ADVICE}.')
    if recorded and 'env' in found and not found['env'] and (copy := recorded_env_id(workdir)) is not None:
        found['env'].append(copy)
    held: dict[str, str | None] = {}
    for kind in kinds:
        value = found[kind][0].value if found[kind] else None
        if value is not None and not ID_PATTERN.match(value):
            raise MalformedError(f'the {kind} id is not an id (it holds {value[:40]!r}); fix it before it is handed over')
        held[kind] = value
    return held


def held_id(workdir: Path, kind: str) -> str | None:
    """The id an unlinked workspace holds for `kind`. See `held_ids`."""
    return held_ids(workdir, (kind,))[kind]


def _first_sha(kind: str, found: list[Copy]) -> str | None:
    if not found:
        return None
    value = found[0].value
    if not artifact_address.SHA_PATTERN.match(value):
        raise MalformedError(f'{found[0].where} does not hold a commit sha (it holds {value[:40]!r}): restore it from git.')
    return value


def shas(workdir: Path, kinds: tuple[str, ...] = artifact_address.KINDS) -> dict[str, str | None]:
    """The commit the workdir's workspace names for each of `kinds`: the first copy of each, or None when there is none.

    `ci.yaml` and the manifest are parsed once for all kinds. Raises `ConflictError` when a copy holds merge conflict markers and
    `MalformedError` (a `ConflictError`) when a copy is not a full commit sha, so no caller sends or builds a URL from one."""
    found, conflicted = _scan(workdir, kinds)
    if conflicted:
        raise ConflictError(f'{", ".join(conflicted)} has a merge conflict: {CONFLICT_ADVICE}.')
    return {kind: _first_sha(kind, found[kind]) for kind in kinds}


def committed_sha(workdir: Path, kind: str) -> str | None:
    """The commit the workdir's workspace names for `kind`: the first copy, or None when there is none. See `shas`."""
    return shas(workdir, (kind,))[kind]


#: What a customer runs to link the ids a folder holds from before the update. The skills spell the same command.
LINK_COMMAND = '"$PLURAI_PY" "${CLAUDE_PLUGIN_ROOT}/scripts/artifact_link.py" ensure --workdir'

_LABELS = {'scenarios': 'scenario set', 'evals': 'eval set', 'env': 'env'}


def link_command(workdir: Path) -> str:
    """The one command that links what `workdir` holds by id."""
    return f'{LINK_COMMAND} "{workdir}"'


def require_linked(workdir: Path, kinds: tuple[str, ...] = artifact_address.KINDS) -> None:
    """Raise `UnlinkedError` when the workspace holds one of `kinds` by id and names no commit for it.

    A folder that plugin 1.1 made holds its artifacts by id; reading it as empty would send the customer to build what exists. The
    reader names the one command that links it instead, and writes nothing. A kind with a commit, or with neither, passes.
    """
    named = shas(workdir, kinds)
    waiting = [kind for kind in kinds if named[kind] is None]
    if not waiting:
        return
    held = held_ids(workdir, tuple(waiting), recorded=True)
    unlinked = [f'the {_LABELS[kind]} ({held[kind]})' for kind in waiting if held[kind] is not None]
    if unlinked:
        raise UnlinkedError(f'this folder holds {", ".join(unlinked)} from before the update, as an id and not yet as a commit; run {link_command(workdir)} to link it.')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('kind', choices=sorted(artifact_address.SHA_KINDS))
    parser.add_argument('--workdir', help='the plurai_sim directory or a workspace folder (default: $WORKDIR, else the resolver cascade)')
    parser.add_argument('--absent', metavar='TEXT', help='print TEXT and exit 0 when no copy holds the commit; a copy that is not a sha still exits 2')
    args = parser.parse_args(argv)
    import harness_fingerprint  # noqa: PLC0415 - sibling script: the workdir resolver cascade lives there

    workdir = harness_fingerprint.resolve_workdir(args.workdir)
    marker, key = artifact_address.SHA_KINDS[args.kind]
    try:
        found = copies(workdir, args.kind)
        if not found:
            require_linked(workdir, (args.kind,))
    except ConflictError as error:
        print(f'ERROR(read_id): {error}', file=sys.stderr)
        return 2
    if not found and args.absent is not None:
        print(args.absent)
        return 0
    if not found:
        print(f'read_id: no {marker} for {workdir}: no marker, no `{key}` in a workspace manifest.', file=sys.stderr)
        return 1
    for copy in found:
        if not artifact_address.SHA_PATTERN.match(copy.value):
            print(f'ERROR(read_id): {copy.where} does not hold a commit sha (it holds {copy.value[:40]!r}).', file=sys.stderr)
            return 2
    if len({copy.value for copy in found}) > 1:
        held = ', '.join(f'{copy.where} holds {copy.value}' for copy in found)
        advice = 'Ask the user which commit the workspace should use, and run `write_id_file.py set --kind K` with it.'
        print(f'WARNING(read_id): the copies of {marker} disagree: {held}. Read {found[0].value}, the one CI reads. {advice}', file=sys.stderr)
    print(found[0].value)
    return 0


if __name__ == '__main__':
    from _stdio import utf8_stdio

    utf8_stdio()
    sys.exit(main())
