#!/usr/bin/env python3
"""Print the `workspace_id` this bench sends on every backend call that takes one.

    source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"; python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workspace_id.py"

This module is the one place a workspace id is built (`workspace_of`); the writer, the linker, the run address and the commit
keys all call it, so the id a skill sends with a commit sha is the id the commit was made under.

A named workspace is a folder `plurai_sim/envs/<alias>/` (the workdir while its env is active, or the folder `ci.yaml` names when
`plurai_sim/` is the workdir and that folder holds a `plurai.env.yaml`). Its id is the `workspace_id` its manifest holds, else
`<bench_id>.<alias>`. Any other workdir is the default workspace, whose id is `<bench_id>`.
Exit 0 = printed · 2 = no bench resolved, the marker or the manifest is unreadable.

WHY. The backend files the trace brief under `{trace_storage_root}/{workspace_id}/brief` and
nothing else scopes it — not the agent, not the organisation (one per box). An omitted id is the
shared `default` slot, so two benches on one box read and overwrite each other's brief; an env
alias alone is a repo-local directory name, so `prod` in two repos is one slot. The bench id is
an opaque random token minted ONCE into `plurai_sim/.workspace_id` (beside `envs/`, never inside
one), so every env of a bench shares it and no other bench can.

IT IDENTIFIES THE BENCH, NOT A RUN. It is committed with the bench (a clone keeps its brief) and a
reset of the per-run markers (`.scenario_sha`, `.eval_sha`, `.env_sha`, … and
`artifacts/suite_state.json`) must leave it in place: a re-minted id orphans the published brief.
A bench COPY meant to be independent deletes it, and the next call mints a fresh one.

An unreadable marker is refused, never overwritten — overwriting is the same orphaning.

The manifest is read through `read_id.py`, which reads a top-level scalar with PyYAML when it imports and with a line reader
when it does not, so a skill snippet's bare `python3` runs this.
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import artifact_address  # noqa: E402 - sibling script: the workspace-name rule and the manifest key
import harness_fingerprint  # noqa: E402 - sibling script: the workdir resolver cascade lives there
import read_id  # noqa: E402 - sibling script: which folder holds a workspace's commits, and the reader of its manifest

MARKER = '.workspace_id'

#: A single path-safe segment — what the backend's `_sanitize_workspace_id` passes through as-is.
_PLAIN = artifact_address.BENCH_ID_PATTERN


def bench_root(workdir: Path) -> tuple[Path, str | None]:
    """The `plurai_sim/` that owns the marker, and the env alias when `workdir` is a named workspace."""
    if workdir.parent.name == 'envs' and workdir.parent.parent.name == 'plurai_sim':
        return workdir.parent.parent, workdir.name
    return workdir, None


def bench_id(root: Path) -> str:
    """Read the bench id, minting it on first use. Two concurrent first calls agree: the mint
    is a hard link onto the marker name, which exactly one of them wins."""
    marker = root / MARKER
    if not marker.exists():
        tmp = root / f'{MARKER}.{os.getpid()}.tmp'
        tmp.write_text(secrets.token_hex(8) + '\n', encoding='utf-8')
        try:
            os.link(tmp, marker)
        except FileExistsError:
            pass
        finally:
            tmp.unlink(missing_ok=True)
    value = marker.read_text(encoding='utf-8').strip()
    if not _PLAIN.fullmatch(value):
        raise ValueError(f'{marker} does not hold a plain id ({value!r}); refusing to re-mint — a new id orphans '
                         'the brief the old one published. Restore it from git, or delete it to start a fresh bench.')
    return value


class Refused(Exception):
    """A workspace id that cannot be built, or an answer or call a writer will not act on. Nothing has been written."""


class Home(NamedTuple):
    """Where a workspace's commits are held: the manifest of `directory`, or the markers in it."""

    directory: Path
    manifest: bool


def home_of(workdir: Path) -> Home:
    """The named workspace's manifest folder, else `plurai_sim/` for the default workspace.

    In `plurai_sim/` the workspace folder `ci.yaml` names counts when it holds a manifest: that is the workspace a fresh clone
    reads, and a marker in the root would sit behind its manifest.
    """
    if read_id.is_env_dir(workdir):
        return Home(workdir, True)
    env_dir = read_id.ci_env_dir(workdir)
    return Home(env_dir, True) if read_id.has_manifest(env_dir) else Home(workdir, False)


def _checked(value: object, what: str) -> str:
    try:
        return artifact_address.check_workspace_id(value)
    except ValueError as exc:
        raise Refused(f'{what}: {exc}; nothing was done') from exc


def _bench_of(directory: Path) -> tuple[str, str | None]:
    """`(bench id, alias)` of a workspace folder or of `plurai_sim/`; the bench id is minted on first use."""
    root, alias = bench_root(directory)
    try:
        return bench_id(root), alias
    except (OSError, ValueError) as exc:
        raise Refused(f'no workspace id: {exc}; nothing was done') from exc


def workspace_id_of(directory: Path) -> str:
    """The workspace id a folder builds: `<bench id>.<alias>` for a workspace folder, the bench id for `plurai_sim/`.

    The result is checked against the workspace-name rule, so a folder name that breaks it is refused before it is sent anywhere.
    """
    bench, alias = _bench_of(directory)
    return _checked(f'{bench}.{alias}' if alias else bench, 'the workspace id built from the folder name')


def held_workspace_id(home: Home) -> str:
    """The workspace id the commits of `home` were made under: the manifest's own `workspace_id`, else the id the folder builds.

    The manifest's value wins so that renaming a workspace folder never points its shas at another workspace's repositories. It must
    be a plain workspace name and belong to this bench (the bench id alone, or the bench id and a `.`-separated alias): a manifest
    that names another bench's workspace, or a path, is refused.
    """
    held = read_id.manifest_scalar(home.directory, artifact_address.WORKSPACE_KEY) if home.manifest else None
    if held is None:
        return workspace_id_of(home.directory)
    workspace = _checked(held, f'`{artifact_address.WORKSPACE_KEY}` in {home.directory / read_id.MANIFEST}')
    bench, _alias = _bench_of(home.directory)
    if workspace != bench and not workspace.startswith(f'{bench}.'):
        raise Refused(
            f'`{artifact_address.WORKSPACE_KEY}` in {home.directory / read_id.MANIFEST} names a workspace of another bench (this bench is {bench}); nothing was done'
        )
    return workspace


#: The ids `workspace_of` has built, by resolved workdir: one command asks for the same workspace's id many times, and each build
#: reads `ci.yaml`, the manifest and the bench marker. A refusal is never kept.
_BUILT: dict[Path, str] = {}


def workspace_of(workdir: Path) -> str:
    """The workspace id of the workspace `workdir` belongs to: the one source of the id a call sends beside a commit sha.

    Built once per resolved workdir in a process; `forget_built` drops them after a file the id is built from changes."""
    key = workdir.resolve()
    if key not in _BUILT:
        _BUILT[key] = held_workspace_id(home_of(workdir))
    return _BUILT[key]


def forget_built() -> None:
    """Drop every id `workspace_of` has kept, so the next call reads the files again."""
    _BUILT.clear()


def existing_workspace_of(workdir: Path) -> str | None:
    """`workspace_of` for a reader that never mints: None while the bench has no id, which means nothing was ever delivered under it."""
    root, _alias = bench_root(workdir)
    if not (root / MARKER).exists():
        return None
    return workspace_of(workdir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--workdir', help='defaults to $WORKDIR, else the resolver cascade')
    args = parser.parse_args(argv)

    workdir = harness_fingerprint.resolve_workdir(args.workdir)
    root, _alias = bench_root(workdir)
    if not root.is_dir():
        print(f'ERROR(workspace_id): {root} is not a bench directory.', file=sys.stderr)
        return 2
    try:
        print(workspace_of(workdir))
    except (Refused, read_id.ConflictError, OSError) as exc:
        print(f'ERROR(workspace_id): {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    from _stdio import utf8_stdio

    utf8_stdio()
    sys.exit(main())
