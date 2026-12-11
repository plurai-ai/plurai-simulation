#!/usr/bin/env python3
"""Link a workspace's artifacts to commits on the backend: the first-call import, save-as, and the mock a switch uses.

    artifact_link.py ensure   [--workdir DIR]
    artifact_link.py copy     --to-env-dir DIR [--workdir DIR]
    artifact_link.py mock-url [--workdir DIR] [--env-dir DIR] [--server-url URL] [--write] [--wake]

Every command takes `--workdir DIR` (default: `$WORKDIR`, else the resolver cascade, as `write_id_file.py` does).

ENSURE. A workspace that was built before commits holds the ids of its env, scenario set and eval set. For each kind that holds an id
and no commit, `ensure` hands the id to the backend (`import_artifact`; the calls go at once), receives the sha of the commit the artifact became, and
writes it through `write_id_file.py`: the manifest of a named workspace, the markers of the default workspace. The id it replaces goes.
The env id is read from every place plugin 1.1 recorded it (`read_id.held_ids`): the marker, the manifest, the world phase of
`artifacts/suite_state.json`, and the mock URL. A workspace with nothing to hand over makes no backend call, so every flow may run `ensure`
first; it is idempotent, and the backend answers a repeated import with the same sha. A kind the backend refuses (an edit session still
holds the artifact) is named and left for the next run; the other kinds are still linked.

The runs plugin 1.1 made name the sets they measured by id, and the final pair is not always the pair a run measured. `ensure` also
imports every scenario set and eval set id those runs name (`linked_ids.wanted`) and records each answer in `artifacts/linked_ids.json`, so
`run_address.py of-run` reads an old run offline. A refusal of such an id is recorded with its reason and never fails the command: the id
belongs to a run, not to the workspace.

A BACKEND OLDER THAN THIS PLUGIN. Before the first write, `ensure` reads the argument contract the backend publishes (`backend_generation.py`; Step 0's `backend_check.py` asks the same question first). A backend
built before artifact history has no `import_artifact`; `ensure` says so in plain words, exits 9, and has written nothing: no marker, no
`.workspace_id`, no link file. A backend that answers an unknown tool for `import_artifact` is named the same way.

COPY. Saving a workspace under a new name carries its three commits: `copy` runs `ensure` on the source, then asks the backend
(`copy_artifact`) to make each commit readable in the new workspace under the same sha. The new workspace's id is the id of
`--to-env-dir`. `write_id_file.py to-manifest` then records the commits in that folder's manifest.

MOCK-URL. A mock runs one commit of an env at `<backend>/mock/<workspace id>/<env sha>/`. `mock-url` builds that URL from the env sha
the workspace names and prints it; `--write` puts it in `<workdir>/.mock_service_url`, and `--wake` makes the health call that starts the
mock when it is not running (exit 1 when it does not answer `ok`). `--env-dir` names the folder whose manifest holds the commit, for a
switch that has not made that folder the workdir yet.

Exit codes: 0 done, or nothing to do · 1 the mock did not answer, or the workspace has no env commit · 2 a refused file or a usage error (a
merge conflict in a manifest, a marker that is not an id) · 9 the backend is older than this plugin · 3, 7 and 8 are `mcp_call.py`'s (no usable login, a version refusal, a credit
refusal): its stderr is printed unchanged and no kind after the failing one is written · 4, 5 and 6 are `mcp_call.py`'s transport, protocol
and tool failures for one kind: that kind is named on stderr, the others still run, and the first such code is the exit code.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / 'skills' / 'manage-envs' / 'scripts'))
sys.path.insert(0, str(HERE.parent / 'hooklib'))

import artifact_address  # noqa: E402 - sibling script: the kinds, the sha pattern, the mock address
import backend_generation  # noqa: E402 - sibling script: which generation of backend answers
import harness_fingerprint  # noqa: E402 - sibling script: the workdir resolver cascade lives there
import linked_ids  # noqa: E402 - sibling script: the commits the ids of old runs became
import mcp_call  # noqa: E402 - sibling script: the one call of a backend tool over plain HTTP
import read_id  # noqa: E402 - sibling script: the one reader of the ids and commits a workspace holds
import workspace_id  # noqa: E402 - sibling script: the one builder of the workspace id
import write_id_file  # noqa: E402 - sibling script: the one writer of them

#: The exits that end the run at once: no login, a version refusal, a credit refusal. Said as printed, alone.
_STOPPING = (3, 7, 8)
#: The backend is older than this plugin (it was built before artifact history).
EXIT_OLDER_BACKEND = 9

#: `(tool, arguments) -> (exit code, stdout, stderr)`; the tool's own JSON payload is the stdout.
Caller = Callable[[str, dict], tuple[int, str, str]]
mcp_caller: Caller = mcp_call.call


class Stop(Exception):
    """A refusal that ends the run: its text is printed as the child printed it."""

    def __init__(self, code: int, text: str) -> None:
        super().__init__(text)
        self.code = code
        self.text = text


#: What the error line adds for one kind that did not go through. Only a transport failure (exit 4) is worth running again at once;
#: a refusal or a malformed answer stays as it is until its cause is gone, and the next call retries it.
_RETRY = {4: ' Run the same command again.'}
_KEPT = ' The id stays in place and the next call tries again.'


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), 'no detail')


def _unknown_tool(out: str, err: str) -> bool:
    """Whether a failed call is the backend not knowing the tool: the answer of a backend built before the tool existed."""
    return 'unknown tool' in f'{out}\n{err}'.lower()


def _answer(caller: Caller, tool: str, arguments: dict) -> tuple[dict | None, int, str]:
    """`(answer, exit code, reason)` of one backend call. Raises `Stop` on the exits that end the run, and on a backend that does not know `import_artifact`."""
    code, out, err = caller(tool, arguments)
    if code in _STOPPING:
        raise Stop(code, err)
    if code == 6 and tool == 'import_artifact' and _unknown_tool(out, err):
        raise Stop(EXIT_OLDER_BACKEND, backend_generation.older_backend_text())
    if code != 0:
        return None, code, _first_line(err)
    try:
        answer = json.loads(out)
    except ValueError:
        return None, 5, f'{tool} answered something that is not JSON'
    return (answer, 0, '') if isinstance(answer, dict) else (None, 5, f'{tool} answered something that is not an object')


#: How many left-out names the line shows, and the longest name shown whole.
_SHOWN_NAMES = 3
_NAME_LIMIT = 60


def _left_out_sentence(names: object) -> str:
    """One sentence for the files the backend left out of the commit: how many, the first few, where they stay. Empty when there are none."""
    if not isinstance(names, list):
        return ''
    kept = [' '.join(name.split()) for name in names if isinstance(name, str) and name.strip()]
    if not kept:
        return ''
    shown = ', '.join(name if len(name) <= _NAME_LIMIT else f'{name[: _NAME_LIMIT - 3]}...' for name in kept[:_SHOWN_NAMES])
    more = f' and {len(kept) - _SHOWN_NAMES} more' if len(kept) > _SHOWN_NAMES else ''
    count = f'{len(kept)} file{"s" if len(kept) != 1 else ""}'
    return f'{count} of the old folder {"were" if len(kept) != 1 else "was"} left out ({shown}{more}); they stay in the old folder on the backend and are not part of the linked artifact.'


def told_to_customer(kind: str, answer: dict, written: str) -> str:
    """The line a customer reads for one linked kind: the one place a backend import answer becomes text.

    `answer` is the backend's whole answer, and every field this function does not read is ignored, so an answer that gains a field links
    exactly as before. It reads two optional fields: `note`, a sentence for the customer, shown as given, and `left_out`, the names of files
    of the old folder that are not part of the commit. A field of another shape is ignored. `written` says what `write_id_file.py` put in the folder.
    """
    line = f'{kind}: linked ({"copied" if answer.get("copied") else "imported"}); {written}'
    note = answer.get('note')
    extra = [' '.join(note.split()) if isinstance(note, str) else '', _left_out_sentence(answer.get('left_out'))]
    return ' '.join([line, *(part for part in extra if part)])


class _Job(NamedTuple):
    """One id handed to the backend: `owned` when the workspace holds it (its commit is written), else it only names a set an old run measured."""

    kind: str
    artifact_id: str
    owned: bool


def _held_ids(workdir: Path, named: dict[str, str | None]) -> dict[str, str | None]:
    """The id each kind holds beside no commit: the markers and the manifest, and for an env with neither, the places 1.1 also recorded it."""
    held = read_id.held_ids(workdir)
    if held['env'] is None and named['env'] is None:
        held['env'] = read_id.held_ids(workdir, ('env',), recorded=True)['env']
    return held


def ensure(workdir: Path, caller: Caller = mcp_caller, contracts: Callable[[], dict | None] | None = None) -> tuple[int, list[str]]:
    """Link every kind that holds an id and no commit, and every set an old run measured. `(exit code, one line per kind that had something to do)`.

    The imports run at once; their answers are handled in `KINDS` order, then in run order, and a refusal that ends the run is raised
    only after every call has returned. `contracts` reads the backend's published contracts (default `backend_generation.read`); a backend
    that names artifacts by id raises `Stop` before anything is written.
    """
    named = read_id.shas(workdir)
    held = _held_ids(workdir, named)
    artifacts = workdir / 'artifacts'
    document = linked_ids.load(artifacts)
    jobs = [_Job(kind, held[kind], True) for kind in artifact_address.KINDS if held[kind] is not None and named[kind] is None]
    owned = {(job.kind, job.artifact_id) for job in jobs}
    found, scanned = linked_ids.wanted(workdir, document, [value for value in (held['scenarios'],) if value])
    for kind, ids in found.items():
        jobs += [_Job(kind, artifact_id, False) for artifact_id in ids if (kind, artifact_id) not in owned]
    changed = linked_ids.mark_read(document, scanned)
    lines: list[str] = []
    failed = 0
    if jobs and backend_generation.predates_history((contracts or backend_generation.read)()):
        raise Stop(EXIT_OLDER_BACKEND, backend_generation.older_backend_text())
    for kind in artifact_address.KINDS:
        if held[kind] is not None and named[kind] is not None:
            # A workspace names a kind by commit, so an id beside one is dropped without a backend call: importing it would make a
            # second root commit the workspace does not name. The line names the id, which stays on the backend.
            sha = named[kind]
            written = write_id_file.apply_sha(workdir, kind, sha, refresh=False)
            lines.append(f'{kind}: kept the commit {sha[:12]}; the id {held[kind]} beside it is dropped because the workspace names its {kind} by commit; {written}')
    if not jobs:
        if changed:
            linked_ids.save(artifacts, document)
        return failed, lines
    minted = workspace_id.existing_workspace_of(workdir) is None
    workspace = workspace_id.workspace_of(workdir)
    try:
        with ThreadPoolExecutor(max_workers=len(artifact_address.KINDS)) as pool:
            answers = [pool.submit(_answer, caller, 'import_artifact', {'workspace_id': workspace, 'kind': job.kind, 'artifact_id': job.artifact_id}) for job in jobs]
            results = [future.result() for future in answers]  # a `Stop` from any call is raised here, before any write
    except Stop as stop:
        if minted and stop.code == EXIT_OLDER_BACKEND:
            # The bench id was minted for this call alone; a backend that cannot hold the link leaves the folder as it found it.
            (workspace_id.bench_root(workdir)[0] / workspace_id.MARKER).unlink(missing_ok=True)
            workspace_id.forget_built()
        raise
    runs_linked = 0
    for job, (answer, code, reason) in zip(jobs, results):
        if answer is None:
            if not job.owned:
                if code == 6:
                    linked_ids.refuse(document, job.kind, job.artifact_id, reason)
                    changed = True
                continue
            print(f'ERROR(artifact_link): the {job.kind} was not linked: {reason}.{_RETRY.get(code, _KEPT)}', file=sys.stderr)
            failed = failed or code
            continue
        imported = answer.get('sha')
        if not isinstance(imported, str) or not artifact_address.SHA_PATTERN.match(imported):
            if job.owned:
                print(f'ERROR(artifact_link): the {job.kind} was not linked: the backend named no commit sha.', file=sys.stderr)
                failed = failed or 5
            continue
        linked_ids.record(document, job.kind, job.artifact_id, imported)
        changed = True
        if job.owned:
            lines.append(told_to_customer(job.kind, answer, write_id_file.apply_sha(workdir, job.kind, imported, refresh=False)))
        else:
            runs_linked += 1
    changed = linked_ids.mark_read(document, scanned) or changed
    if runs_linked:
        lines.append(f'runs: linked {runs_linked} set(s) that earlier runs measured, so those runs are read by commit')
    if changed:
        document['workspace_id'] = workspace
        linked_ids.save(artifacts, document)
    return failed, lines


def copy(workdir: Path, to_env_dir: Path, caller: Caller = mcp_caller) -> tuple[int, list[str]]:
    """Make each commit of the workspace readable in the workspace of `to_env_dir`, under the same sha.

    The copies of the kinds run at once; their answers are handled in `KINDS` order."""
    code, lines = ensure(workdir, caller)
    if code:
        return code, lines
    source = workspace_id.workspace_of(workdir)
    target = workspace_id.workspace_id_of(to_env_dir)
    named = {kind: sha for kind, sha in read_id.shas(workdir).items() if sha is not None}
    failed = 0
    with ThreadPoolExecutor(max_workers=len(artifact_address.KINDS)) as pool:
        answers = {
            kind: pool.submit(_answer, caller, 'copy_artifact', {'workspace_id': source, 'kind': kind, 'sha': sha, 'to_workspace_id': target, 'to_kind': kind})
            for kind, sha in named.items()
        }
        for kind in artifact_address.KINDS:
            if kind not in named:
                continue
            answer, code, reason = answers[kind].result()
            if answer is None:
                print(f'ERROR(artifact_link): the {kind} commit was not copied: {reason}.{_RETRY.get(code, "")}', file=sys.stderr)
                failed = failed or code
                continue
            kept = answer.get('kept_destination') or []
            lines.append(f'{kind}: copied {named[kind][:12]}' + (f'; the new workspace kept its own {len(kept)} file(s)' if kept else ''))
    return failed, lines


def mock_url(env_dir: Path, server_url: str) -> str | None:
    """The absolute URL of the mock of the env commit `env_dir`'s workspace names, or None when it names none."""
    sha = read_id.committed_sha(env_dir, 'env')
    if sha is None:
        return None
    workspace = workspace_id.workspace_of(env_dir)
    return artifact_address.mock_url(server_url, workspace, sha)


def wake(url: str) -> bool:
    """The health call that starts the mock when it is not running; True when it answers `ok`. The bearer goes only where the
    session pin allows, as `probe_mock.py` sends it."""
    import probe_mock  # noqa: PLC0415 - the one health request that guards the bearer

    return probe_mock.healthy(url)


def main(argv: list[str] | None = None, *, caller: Caller = mcp_caller) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='cmd', required=True)

    def add_workdir(p: argparse.ArgumentParser) -> None:
        p.add_argument('--workdir', help='the plurai_sim directory or a workspace folder (default: $WORKDIR, else the resolver cascade)')

    add_workdir(sub.add_parser('ensure', help='link the ids a workspace holds to commits'))
    c = sub.add_parser('copy', help="carry a workspace's commits to the workspace of a saved folder")
    c.add_argument('--to-env-dir', required=True, type=Path)
    add_workdir(c)
    m = sub.add_parser('mock-url', help="the URL of the mock of the workspace's env commit")
    m.add_argument('--env-dir', type=Path, help='the folder whose manifest names the commit (default: the workdir)')
    m.add_argument('--server-url', help='the backend base (default: the resolved backend)')
    m.add_argument('--write', action='store_true', help='write the URL to <workdir>/.mock_service_url')
    m.add_argument('--wake', action='store_true', help='make the health call that starts the mock')
    add_workdir(m)

    args = parser.parse_args(argv)
    workdir = harness_fingerprint.resolve_workdir(args.workdir)
    try:
        if args.cmd == 'ensure':
            code, lines = ensure(workdir, caller)
        elif args.cmd == 'copy':
            code, lines = copy(workdir, args.to_env_dir, caller)
        else:
            return _mock_command(workdir, args)
    except Stop as stop:
        print(stop.text, end='' if stop.text.endswith('\n') else '\n', file=sys.stderr)
        return stop.code
    except (write_id_file.Refused, read_id.ConflictError, ValueError, OSError) as exc:
        print(f'ERROR(artifact_link): {exc}', file=sys.stderr)
        return 2
    for line in lines:
        print(f'artifact_link: {line}')
    return code


def _mock_command(workdir: Path, args: argparse.Namespace) -> int:
    env_dir = args.env_dir or workdir
    server = args.server_url
    if not server:
        import url_guard  # noqa: PLC0415 - the resolved backend, as every script that reaches it asks

        server = url_guard.server_url()
    if not server:
        print('ERROR(artifact_link): no backend is configured; log in first.', file=sys.stderr)
        return 3
    try:
        url = mock_url(env_dir, server)
    except (write_id_file.Refused, read_id.ConflictError, ValueError, OSError) as exc:
        print(f'ERROR(artifact_link): {exc}', file=sys.stderr)
        return 2
    if url is None:
        print(f'artifact_link: {env_dir} names no env commit yet; a suite run makes the env.', file=sys.stderr)
        return 1
    if args.write:
        artifact_address.write_mock_url(workdir, url)
    print(url)
    if args.wake and not wake(url):
        print('artifact_link: the mock did not answer its health check.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    from _stdio import utf8_stdio

    utf8_stdio()
    sys.exit(main())
