#!/usr/bin/env python3
"""The address a run, a re-run and a report work on: the workspace id and the commit sha of each kind.

    run_address.py workspace [--workdir DIR]
    run_address.py flags     [--workdir DIR] [--absent-ok]
    run_address.py show      [--workdir DIR]
    run_address.py of-run    RUN_DIR [--workdir DIR]

`workspace` prints the workspace id the workdir's commits were made under. `flags` prints the runner's four address flags
(`--workspace-id`, `--scenario-sha`, `--eval-sha`, `--env-sha`), one shell-quoted line, for a kind the workspace names; a
kind with no commit leaves its flag out. `show` prints the same as JSON. Both read the shas through `read_id.py`, so a
named workspace is read from its manifest and the default workspace from its markers.

`of-run` prints, as JSON, the address a saved run measured: the `workspace_id`, `eval_sha` and `scenario_sha` the runner stamped as `address` in
`RUN_DIR/run_summary.json`. A run is scored, uploaded and diagnosed on that address, however the manifest has moved since. A run made
before commits stamped none: it is read through the link (`linked_ids.py`), which `artifact_link.py ensure` writes to the `artifacts/` folder that holds
the run's folder (`--workdir` names the working folder when the run lives elsewhere). `of-run` exits 1 and prints, for each set the run
measured, why its commit cannot be named: the run records no id for it, the backend refused to link it, or `ensure` has not linked it yet
(the message names that command).

`flags` and `show` read the workspace's own commits. A kind the folder holds only by id, from before the update, is not read as empty:
the command exits 2 and names the one command that links it (`read_id.require_linked`).

A run is started with these flags spelled out, never left to the manifest: the recorded runner command is then the rerun
file, and it names the commits the run measured however the manifest moves afterwards.

Exit codes: 0 printed · 1 `flags` found no commit at all (the workspace has nothing to run; `--absent-ok` makes that 0), or `of-run`
cannot name the commits of the run · 2 a copy that is not a sha, a merge conflict, no workspace id, or a kind held only by id.

Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import artifact_address  # noqa: E402 - sibling script: the names of the keys and the sha pattern
import linked_ids  # noqa: E402 - sibling script: the commits the ids of an old run became
import read_id  # noqa: E402 - sibling script: the one reader of the commits a workspace holds
import workspace_id  # noqa: E402 - sibling script: the one builder of the workspace id a workdir's commits belong to

#: The runner flag of each key of the address.
FLAGS = {
    artifact_address.WORKSPACE_KEY: '--workspace-id',
    artifact_address.SCENARIO_KEY: '--scenario-sha',
    artifact_address.EVAL_KEY: '--eval-sha',
    artifact_address.ENV_KEY: '--env-sha',
}


def env_sha(workdir: Path) -> str:
    """The env commit the workdir's workspace names; empty when it names none. A conflicted copy raises `read_id.ConflictError`."""
    return read_id.committed_sha(workdir, 'env') or ''


def env_sha_or_empty(workdir: Path) -> str:
    """What names the env a record was made on: the env commit, or empty when the workspace names none or its copy is in conflict.

    Records of a probe or a waiver are kept under this key and read only where it is the same, so an edit of the env, which makes a
    new commit, retires them without anything having to delete them. An empty key matches nothing.
    """
    try:
        return env_sha(workdir)
    except read_id.ConflictError:
        return ''


def address(workdir: Path) -> dict[str, str]:
    """The keys of the address the workdir's workspace holds, in manifest order: the workspace id, then each kind's sha that exists.

    Empty when no kind has a commit and none is held by id: a workspace with nothing built has no address to run on. A kind held only
    by id raises `read_id.UnlinkedError`, and a copy that is not a full sha (or is in conflict) is refused by `read_id.py`
    (`read_id.ConflictError`), never passed to a run.
    """
    read_id.require_linked(workdir)
    named = read_id.shas(workdir)
    held = {key: sha for key in artifact_address.ADDRESS_KEYS[1:] if (sha := named[artifact_address.KIND_OF_KEY[key]]) is not None}
    if not held:
        return {}
    return {artifact_address.WORKSPACE_KEY: workspace_id.workspace_of(workdir), **held}


def resolve(workdir: Path | None, overrides: dict[str, str | None]) -> dict[str, str]:
    """`{key: value}` for each key of `overrides`: the override when it is given, else what the workdir's workspace holds, else empty.

    The workdir is read only when an override is missing (`workdir` may be None when none is). A copy that is not a full sha, or is
    in conflict, raises as `address` does.
    """
    held = {} if workdir is None or all(overrides.values()) else address(workdir)
    return {key: str(value or held.get(key) or '') for key, value in overrides.items()}


def flags(workdir: Path) -> list[str]:
    """The runner flags that name `address(workdir)`, as argv parts."""
    return [part for key, value in address(workdir).items() for part in (FLAGS[key], value)]


def stamped_of(summary: object) -> dict:
    """The `address` object of a parsed `run_summary.json`, as it stands; empty when the summary holds none."""
    found = summary.get('address') if isinstance(summary, dict) else None
    return found if isinstance(found, dict) else {}


def stamped(run_dir: Path) -> dict | None:
    """The `address` object the runner stamped in `run_dir/run_summary.json` (empty when it stamped none); None when the file cannot be read."""
    try:
        summary = json.loads((run_dir / 'run_summary.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return stamped_of(summary)


def run_address(run_dir: Path) -> dict[str, str] | None:
    """`{workspace_id, eval_sha, scenario_sha}` the runner stamped on the run in `run_dir`; None when it stamped no eval and scenario commit."""
    stamped_address = stamped(run_dir) or {}
    keys = (artifact_address.WORKSPACE_KEY, artifact_address.EVAL_KEY, artifact_address.SCENARIO_KEY)
    held = {key: stamped_address[key] for key in keys if isinstance(stamped_address.get(key), str) and stamped_address[key]}
    return held if len(held) == len(keys) else None


def _artifacts_of(run_dir: Path, workdir: str | None) -> Path:
    """The `artifacts/` folder that holds the link for `run_dir`: the one the run sits in, else the one under the resolved working folder."""
    resolved = run_dir.resolve()
    if resolved.parent.name == 'runs' and resolved.parent.parent.name == 'artifacts':
        return resolved.parent.parent
    import harness_fingerprint  # noqa: PLC0415 - sibling script: the workdir resolver cascade lives there

    return harness_fingerprint.resolve_workdir(workdir) / 'artifacts'


def _of_run(run_dir: Path, workdir: str | None) -> int:
    """Print the address of `run_dir`: the one the runner stamped, else the one its ids were linked as."""
    if not run_dir.is_dir():
        print(f'ERROR(run_address): {run_dir} is not a run folder.', file=sys.stderr)
        return 1
    held_by_run = run_address(run_dir)
    if held_by_run is None:
        artifacts = _artifacts_of(run_dir, workdir)
        held_by_run, problems = linked_ids.of_run(run_dir, artifacts, read_id.link_command(artifacts.parent))
    if held_by_run is None:
        print(f'ERROR(run_address): {run_dir} was made before the update and its commits cannot be named: {"; ".join(problems)}.', file=sys.stderr)
        return 1
    print(json.dumps(held_by_run, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='cmd', required=True)
    for name in ('workspace', 'flags', 'show'):
        p = sub.add_parser(name)
        p.add_argument('--workdir', help='the plurai_sim directory or a workspace folder (default: $WORKDIR, else the resolver cascade)')
        if name == 'flags':
            p.add_argument('--absent-ok', action='store_true', help='print nothing and exit 0 when the workspace holds no commit')
    of_run = sub.add_parser('of-run')
    of_run.add_argument('run_dir', type=Path)
    of_run.add_argument('--workdir', help='the working folder, when the run folder is not under its `artifacts/runs/`')
    args = parser.parse_args(argv)
    if args.cmd == 'of-run':
        return _of_run(args.run_dir, args.workdir)
    import harness_fingerprint  # noqa: PLC0415 - sibling script: the workdir resolver cascade lives there

    workdir = harness_fingerprint.resolve_workdir(args.workdir)
    try:
        if args.cmd == 'workspace':
            print(workspace_id.workspace_of(workdir))
            return 0
        held = address(workdir)
    except (workspace_id.Refused, read_id.ConflictError, OSError) as exc:
        print(f'ERROR(run_address): {exc}', file=sys.stderr)
        return 2
    if args.cmd == 'show':
        print(json.dumps(held, indent=1))
        return 0
    if not held:
        if args.absent_ok:
            return 0
        print(f'ERROR(run_address): {workdir} names no scenario, eval or env commit; run /simulation-generate-suite first.', file=sys.stderr)
        return 1
    print(shlex.join(flags(workdir)))
    return 0


if __name__ == '__main__':
    from _stdio import utf8_stdio

    utf8_stdio()
    sys.exit(main())
