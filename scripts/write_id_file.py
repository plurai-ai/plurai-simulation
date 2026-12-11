#!/usr/bin/env python3
"""The one writer of the commit and id files, driven by a backend answer.

    write_id_file.py committed ANSWER|- --kind K          an edit's answer (`sha`) or a done generation job (`detail.sha`)
    write_id_file.py minted    ANSWER|- --replaces ID    an edit tool's answer: the corpus id it minted (`minted_id`)
    write_id_file.py created --kind K  ANSWER|-          an upload's result: `.scenario_bundle_id`, `.doc_examples_set_id`
    write_id_file.py set --kind K SHA                    a commit the user chose
    write_id_file.py cleared --kind K [--sha SHA]        the artifact was deleted: drop its commit (only SHA, when given)
    write_id_file.py from-manifest --env-dir DIR         the corpus handles a saved workspace's manifest holds
    write_id_file.py to-manifest   --env-dir DIR --name N   the handles on disk, into a saved workspace's manifest

Every command takes `--workdir DIR` (default: the resolver cascade, as `workspace_id.py` does).

COMMITS. The env, the scenario set and the eval set of a workspace are named by commit sha (`artifact_address.py` spells the keys
and markers). A named workspace (the workdir is `plurai_sim/envs/<alias>/`, or `plurai_sim/` while `ci.yaml` names a workspace
folder that holds a manifest) holds `workspace_id`, `scenario_sha`, `eval_sha` and `env_sha` in its manifest, beside its other
entries. The default workspace holds each sha in a marker (`.scenario_sha`, `.eval_sha`, `.env_sha`) in `plurai_sim/`, and the
managed ignore block commits all three. Writing a commit also removes the id the workspace holds for that kind (the marker, and
the manifest key), so a workspace never names a kind two ways; `artifact_link.py ensure` is what turns such an id into a commit.

An answer with a null `sha` writes nothing (an edit that was not applied). An answer with no `sha` field is refused, as one with no
`minted_id` is. A generation job that is `done` and carries no `detail.sha` was not started for a workspace's history, and is refused.

A CORPUS keeps its id. An edit of a corpus leaves the id it was made on untouched and ships under a new one, answered as `minted_id:
{kind: corpus, id}` (`null` when nothing shipped). `minted` writes the id file from `minted_id` and from nothing else: not `target_id`
(the draft copy an open edit session works on), not `source_id` (the original). A corpus id sits in up to three markers
(`.corpus_id`, `.corpus_ids`, `.knowledge_bases`), so a minted corpus names the id it replaces with `--replaces`; the command
refuses when no marker holds that id.

UPLOADS. A finished scenario-bundle or doc-examples upload answers `set_id`; `created` writes it as the marker (and, for the doc
examples, the manifest key of a named workspace).

SAVING AN ENV. `to-manifest` records the handles in the workspace folder's manifest: the commits under the saved workspace's own
id, and the corpus and doc-examples ids. The commits reach that workspace through `artifact_link.py copy`, which runs first.
`from-manifest` writes the corpus markers back on a switch.

Output is one line. Exit 0: written, unchanged, or nothing to write. Exit 2: a refused answer or a usage error; every check
(the answer, each id, each manifest and marker it would read, PyYAML) runs before the first write, so nothing was written.
A write that then fails (a file that cannot be replaced) names the files already written, and the same command run again
completes the rest: a file that already holds the value is skipped.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'skills' / 'manage-envs' / 'scripts'))
import artifact_address  # noqa: E402 - sibling script: the names of the sha markers and keys
import harness_fingerprint  # noqa: E402 - sibling script: the workdir resolver cascade lives there
import read_id  # noqa: E402 - sibling script: which workspace folder the root markers copy is decided there
from workspace_id import Home, Refused, held_workspace_id, home_of, workspace_id_of  # noqa: E402 - sibling script: the one builder of the workspace id
from grounding_files import write_atomic  # noqa: E402 - sibling script: the atomic write

#: The manifest filename and the id pattern belong to `read_id`; the writer takes them from there so the two cannot disagree.
MANIFEST = read_id.MANIFEST
_ID = read_id.ID_PATTERN
#: The marker file and manifest key of each commit, from the one table that names them.
SCENARIO_SHA, _SCENARIO_SHA_KEY = artifact_address.SHA_KINDS['scenarios']
EVAL_SHA, _EVAL_SHA_KEY = artifact_address.SHA_KINDS['evals']
ENV_SHA, _ENV_SHA_KEY = artifact_address.SHA_KINDS['env']
CORPUS_ID = '.corpus_id'
CORPUS_IDS = '.corpus_ids'
KNOWLEDGE_BASES = '.knowledge_bases'
SCENARIO_BUNDLE_ID = '.scenario_bundle_id'
DOC_EXAMPLES_SET_ID = '.doc_examples_set_id'

#: The id file of each kind that still has one.
MARKERS = {
    'corpus': CORPUS_ID,
    'scenario_bundle': SCENARIO_BUNDLE_ID,
    'doc_examples': DOC_EXAMPLES_SET_ID,
}
#: The kinds a mutating tool answers as `minted_id.kind`.
MINTED_KINDS = ('corpus',)
#: The kinds an upload answers as `set_id`.
UPLOAD_KINDS = ('scenario_bundle', 'doc_examples')
#: The key of the kind in a workspace manifest.
MANIFEST_KEYS = {
    'corpus': 'corpus_id',
    'doc_examples': 'doc_examples_set_id',
}


#: The files this run has written so far, named `<folder>/<file>`; a failure names them.
_WRITTEN: list[str] = []


def _label(path: Path) -> str:
    return f'{path.parent.name}/{path.name}'


def _write(path: Path, data: str | bytes) -> None:
    """Replace `path` whole, and remember that this run wrote it."""
    write_atomic(path, data)
    _WRITTEN.append(_label(path))


def _require_yaml() -> None:
    """Refuse before the first write when this interpreter cannot read or write a manifest."""
    try:
        import yaml  # noqa: F401, PLC0415 - presence check: the manifest module imports it on its own
    except ImportError as exc:
        raise Refused(
            'PyYAML is not importable under this interpreter, and an workspace manifest needs it: run the writer with "$PLURAI_PY" '
            '(`source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-python.sh"`), not a bare python3; nothing was written'
        ) from exc


def _manifest_of(directory: Path) -> dict:
    """The manifest of `directory` as a mapping, read before any write; a file that is not one is refused."""
    _require_yaml()
    path = directory / MANIFEST
    try:
        manifest = _manifest_module().read_manifest(directory)
    except Exception as exc:  # noqa: BLE001 - PyYAML's error types, an unreadable file: one refusal
        raise Refused(f'{path} cannot be read ({exc}); nothing was written') from exc
    if not isinstance(manifest, dict):
        raise Refused(f'{path} is not a mapping; nothing was written')
    return manifest


def _load(source: str) -> dict:
    try:
        text = sys.stdin.read() if source == '-' else Path(source).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as exc:
        raise Refused(f'cannot read the answer: {exc}') from exc
    try:
        answer = json.loads(text)
    except ValueError as exc:
        raise Refused(f'the answer is not JSON: {exc}') from exc
    if not isinstance(answer, dict):
        raise Refused('the answer is not a JSON object')
    return answer


def _plain_id(value: object, what: str) -> str:
    if not isinstance(value, str) or not _ID.match(value):
        raise Refused(f'{what} is not a plain id: {value!r}')
    return value


def _put(workdir: Path, name: str, value: str) -> bool:
    """Write the marker as one line with no trailing newline. False when it already holds `value`."""
    path = workdir / name
    data = value.encode('utf-8')
    if path.is_file() and path.read_bytes() == data:
        return False
    _write(path, data)
    return True


def _root_copy(workdir: Path) -> Path | None:
    """The simulation directory whose root markers copy `workdir`'s: when `workdir` is the saved workspace CI reads."""
    if not read_id.is_env_dir(workdir) or not _has_manifest(workdir):
        return None
    return workdir.parent.parent if read_id.root_copies(workdir) else None


def _manifest_module():  # noqa: ANN202 - the module, imported on demand: it needs PyYAML
    import env_manifest  # noqa: PLC0415

    return env_manifest


def _has_manifest(workdir: Path) -> bool:
    return (workdir / MANIFEST).is_file()


# --- corpus ------------------------------------------------------------------------------------------------


def _swap(ids: list, old: str, new: str) -> list:
    return [new if i == old else i for i in ids]


def _plan_corpus(workdir: Path, old: str, new: str) -> list[tuple[Path, str]]:
    """The corpus markers that hold `old`, each with the text it takes; nothing is written. `.knowledge_bases` is parsed here."""
    plan: list[tuple[Path, str]] = []
    single = workdir / CORPUS_ID
    if single.is_file() and single.read_text(encoding='utf-8').strip() == old:
        plan.append((single, new))
    listed = workdir / CORPUS_IDS
    if listed.is_file():
        lines = listed.read_text(encoding='utf-8').split('\n')
        if old in [line.strip() for line in lines]:
            plan.append((listed, '\n'.join(new if line.strip() == old else line for line in lines)))
    bases = workdir / KNOWLEDGE_BASES
    if bases.is_file():
        try:
            entries = json.loads(bases.read_text(encoding='utf-8'))
        except ValueError as exc:
            raise Refused(f'{KNOWLEDGE_BASES} is not JSON ({exc}); nothing was written') from exc
        hit = False
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and isinstance(entry.get('corpus_ids'), list) and old in entry['corpus_ids']:
                entry['corpus_ids'] = _swap(entry['corpus_ids'], old, new)
                hit = True
        if hit:
            plan.append((bases, json.dumps(entries, indent=2, ensure_ascii=False)))
    return plan


def _manifest_corpus_update(workdir: Path, old: str, new: str) -> dict:
    manifest = _manifest_of(workdir)
    updates: dict = {}
    if manifest.get('corpus_id') == old:
        updates['corpus_id'] = new
    if isinstance(manifest.get('corpus_ids'), list) and old in manifest['corpus_ids']:
        updates['corpus_ids'] = _swap(manifest['corpus_ids'], old, new)
    bases = manifest.get('knowledge_bases')
    if isinstance(bases, list) and any(isinstance(b, dict) and old in (b.get('corpus_ids') or []) for b in bases):
        updates['knowledge_bases'] = [
            {**b, 'corpus_ids': _swap(b['corpus_ids'], old, new)} if isinstance(b, dict) and old in (b.get('corpus_ids') or []) else b for b in bases
        ]
    return updates


# --- commits ------------------------------------------------------------------------------------------------


def _plain_sha(value: object, what: str) -> str:
    if not isinstance(value, str) or not artifact_address.SHA_PATTERN.match(value):
        raise Refused(f'{what} is not a full commit sha (40 lowercase hex digits): {value!r}')
    return value


def _retire_ids(workdir: Path, home: Home, kind: str) -> list[str]:
    """Remove the id markers a commit replaces, in the workspace folder, in `plurai_sim/` and in the folder CI reads.

    The manifest key goes with the sha write. A root marker belongs to the workspace folder CI reads, so a workspace CI does
    not read leaves it alone.
    """
    marker = read_id.ID_KINDS[kind][0]  # the marker of the id this commit replaces
    folders = [workdir, home.directory]
    root = _root_copy(workdir) if kind in read_id.ROOT_COPY_KINDS else None
    if root is not None:
        folders.append(root)
    removed: list[str] = []
    for folder in dict.fromkeys(folders):
        path = folder / marker
        if path.is_file():
            path.unlink()
            removed.append(f'{folder.name}/{marker}')
    return removed


def apply_sha(workdir: Path, kind: str, sha: str, *, refresh: bool, backend_url: str | None = None) -> str:
    """Write `kind`'s commit where the workspace holds its commits, and remove the id it replaces.

    Every manifest is read and checked before the first write. `refresh` re-fingerprints the inputs (a generation); without it
    only the keys move.
    """
    plain = _plain_sha(sha, 'the commit')
    marker, key = artifact_address.SHA_KINDS[kind]
    id_key = read_id.ID_KINDS[kind][1]  # the manifest key of the id this commit replaces
    home = home_of(workdir)
    wrote: list[str] = []
    if home.manifest:
        prior = _manifest_of(home.directory) if _has_manifest(home.directory) else None
        workspace = held_workspace_id(home)
        current = prior is not None and prior.get(key) == plain and prior.get('workspace_id') == workspace and id_key not in prior
        if not current or refresh:
            module = _manifest_module()
            if prior is None or refresh:
                module.write_manifest(
                    home.directory, name=(prior or {}).get('name') or home.directory.name, backend_url=backend_url, workspace_id=workspace, **{key: plain}
                )
            else:
                module.set_ids(home.directory, {key: plain, 'workspace_id': workspace}, remove=(id_key,), current=prior)
            _WRITTEN.append(_label(home.directory / MANIFEST))
            wrote.append(f'`{key}` in {MANIFEST}')
    elif _put(home.directory, marker, plain):
        wrote.append(marker)
    removed = _retire_ids(workdir, home, kind)
    if not wrote and not removed:
        return f'id-file: {marker if not home.manifest else key} already holds this commit.'
    tail = f'; removed {", ".join(removed)}' if removed else ''
    return f'id-file: wrote {", ".join(wrote) or "nothing new"}{tail}.'


def clear_sha(workdir: Path, kind: str, sha: str | None = None) -> str:
    """Drop the commit the workspace names for `kind`, once the artifact is deleted, so the manifest names no deleted commit.

    With `sha`, the commit is dropped only while the workspace still holds that one: a newer commit is kept. The manifest is
    read and checked before the write.
    """
    checked = _commit_kind(kind)
    plain = None if sha is None else _plain_sha(sha, 'the commit')
    marker, key = artifact_address.SHA_KINDS[checked]
    home = home_of(workdir)
    if home.manifest:
        held = _manifest_of(home.directory).get(key) if _has_manifest(home.directory) else None
    else:
        held = _read_marker(home.directory, marker)
    where = key if home.manifest else marker
    if held is None:
        return f'id-file: {where} holds no commit; nothing to clear.'
    if plain is not None and held != plain:
        return f'id-file: {where} holds another commit than the one named; nothing to clear.'
    if home.manifest:
        _manifest_module().set_ids(home.directory, {}, remove=(key,))
        _WRITTEN.append(_label(home.directory / MANIFEST))
    else:
        (home.directory / marker).unlink()
    return f'id-file: removed {where}.'


def _answer_commit(answer: dict) -> str | None:
    """The commit an answer names: an edit's `sha`, or the `detail.sha` of a done generation job; None when nothing was committed.

    Refuses an answer that has neither field, a generation job that did not finish, and one that was not started for a
    workspace's history.
    """
    if 'sha' in answer:
        found = answer['sha']
        return None if found is None else _plain_sha(found, '`sha`')
    detail = answer.get('detail')
    if isinstance(detail, dict) and 'sha' in detail:
        status = answer.get('status')
        if status != 'done':
            raise Refused(f'the job is `{status}`, not `done`; nothing was written')
        if detail['sha'] is None:
            raise Refused(
                'the job is done but committed nothing: it was not started for a workspace (name `workspace_id` and, for an '
                'artifact that has commits, the `parent_sha`); nothing was written'
            )
        return _plain_sha(detail['sha'], '`detail.sha`')
    raise Refused(
        'the answer has no `sha` field. A commit is named by `sha` on an edit tool\'s or `end_edit_session`\'s answer, and by '
        '`detail.sha` on a finished generation job; nothing was written'
    )


def _commit_kind(kind: str | None) -> str:
    if kind not in artifact_address.SHA_KINDS:
        raise Refused(f'--kind must be one of {", ".join(artifact_address.SHA_KINDS)} for a commit; it is {kind!r}')
    return kind


def committed(workdir: Path, source: str, kind: str | None, backend_url: str | None = None, *, refresh: bool = False) -> str:
    """Write the commit an edit answer or a done generation job names, for `kind`."""
    answer = _load(source)
    return _commit_answer(workdir, answer, kind, backend_url, refresh=refresh)


def _commit_answer(workdir: Path, answer: dict, kind: str | None, backend_url: str | None, *, refresh: bool) -> str:
    checked = _commit_kind(kind)
    found = _answer_commit(answer)
    if found is None:
        return 'id-file: no commit made; nothing written.'
    is_job = 'sha' not in answer
    return apply_sha(workdir, checked, found, refresh=refresh and is_job, backend_url=backend_url)


# --- commands ----------------------------------------------------------------------------------------------


def minted(workdir: Path, source: str, replaces: str | None) -> str:
    """Write the corpus id an edit's `minted_id` names, in place of the id `replaces`. A commit is `committed`'s."""
    answer = _load(source)
    if 'minted_id' not in answer and 'sha' in answer:
        raise Refused('the answer names a commit (`sha`), not a corpus id: write it with `committed --kind K`; nothing was written')
    if 'minted_id' not in answer:
        raise Refused(
            'the answer has no `minted_id` field. Only `minted_id` is a committed id: `target_id` of an open edit session is a '
            'draft copy and `source_id` the original. Pass the answer of the edit tool or of `end_edit_session`.'
        )
    found = answer['minted_id']
    if found is None:
        if replaces is not None:
            _plain_id(replaces, '--replaces')
        return 'id-file: no id minted; nothing written.'
    if not isinstance(found, dict):
        raise Refused(f'`minted_id` is not an object: {found!r}')
    kind = found.get('kind')
    if kind not in MINTED_KINDS:
        raise Refused(
            f'`minted_id.kind` is {kind!r}, not {", ".join(MINTED_KINDS)}: an env, a scenario set and an eval set are named by the `sha` '
            'of an edit, which `committed` writes'
        )
    new = _plain_id(found.get('id'), '`minted_id.id`')
    if replaces is None:
        raise Refused('a minted corpus needs --replaces <the corpus id the edit was made on>: three markers can hold a corpus id')
    old = _plain_id(replaces, '--replaces')
    plan = _plan_corpus(workdir, old, new)
    updates = _manifest_corpus_update(workdir, old, new) if _has_manifest(workdir) else {}
    if not plan and not updates:
        raise Refused(f'no corpus marker in {workdir} holds {old}, so no id file moved')
    changed: list[str] = []
    if updates:
        _manifest_module().set_ids(workdir, updates)
        _WRITTEN.append(_label(workdir / MANIFEST))
        changed.append(MANIFEST)
    for path, text in plan:
        _write(path, text)
        changed.append(path.name)
    return f'id-file: wrote {", ".join(changed)}.'


def created(workdir: Path, kind: str, source: str, backend_url: str | None = None, *, refresh: bool = True) -> str:
    """Write the id a finished upload answers as `set_id`: the marker, and the manifest key of a named workspace."""
    answer = _load(source)
    new = _plain_id(answer.get('set_id'), '`set_id`')
    status = answer.get('status')
    if status != 'done':
        raise Refused(f'the upload is `{status}`, not `done`; nothing was written')
    return _apply_upload(workdir, kind, new, refresh=refresh, backend_url=backend_url)


def _apply_upload(workdir: Path, kind: str, new: str, *, refresh: bool, backend_url: str | None = None) -> str:
    """Write the manifest key of an upload kind when the workdir holds a manifest, then its marker. The manifest is read and
    checked before the first write. `refresh` re-fingerprints the inputs; without it only the key moves."""
    wrote: list[str] = []
    key = MANIFEST_KEYS.get(kind)
    prior = _manifest_of(workdir) if key is not None and _has_manifest(workdir) else None
    if prior is not None and key is not None and (prior.get(key) != new or refresh):
        module = _manifest_module()
        if refresh:
            kwargs: dict[str, Any] = {key: new}
            module.write_manifest(workdir, name=prior.get('name') or workdir.name, backend_url=backend_url, **kwargs)
        else:
            module.set_ids(workdir, {key: new})
        _WRITTEN.append(_label(workdir / MANIFEST))
        wrote.append(MANIFEST)
    if _put(workdir, MARKERS[kind], new):
        wrote.insert(0, MARKERS[kind])
    return f'id-file: wrote {", ".join(wrote)}.' if wrote else f'id-file: {MARKERS[kind]} already holds this id.'


def from_manifest(workdir: Path, env_dir: Path) -> str:
    _require_yaml()
    try:
        manifest = _manifest_module().read_manifest(env_dir)
    except Exception as exc:  # noqa: BLE001 - PyYAML's error types, an unreadable file: one refusal
        raise Refused(f'{env_dir / MANIFEST} cannot be read ({exc}); nothing was written') from exc
    if manifest is None:
        raise Refused(f'no {MANIFEST} in {env_dir}')
    if not isinstance(manifest, dict):
        raise Refused(f'{env_dir / MANIFEST} is not a mapping; nothing was written')
    corpus = manifest.get(MANIFEST_KEYS['corpus'])
    handle = _manifest_id(corpus, MANIFEST_KEYS['corpus']) if corpus else None
    listed = manifest.get('corpus_ids')
    corpus_text = '\n'.join(_manifest_id(i, 'corpus_ids entry') for i in listed) if isinstance(listed, list) and listed else None
    wrote: list[str] = []
    if handle is not None and _put(workdir, MARKERS['corpus'], handle):
        wrote.append(MARKERS['corpus'])
    if corpus_text is not None and (not (workdir / CORPUS_IDS).is_file() or (workdir / CORPUS_IDS).read_text(encoding='utf-8') != corpus_text):
        _write(workdir / CORPUS_IDS, corpus_text)
        wrote.append(CORPUS_IDS)
    return f'id-file: wrote {", ".join(wrote)}.' if wrote else 'id-file: the handles already match the manifest.'


def _manifest_id(value: object, what: str) -> str:
    if not isinstance(value, str) or not _ID.match(value):
        raise Refused(f'the manifest `{what}` is not a plain id: {value!r}; nothing was written')
    return value


def _read_marker(directory: Path, name: str) -> str | None:
    try:
        value = (directory / name).read_text(encoding='utf-8').strip()
    except (OSError, UnicodeDecodeError):
        return None
    return value or None


def to_manifest(env_dir: Path, name: str, from_dir: Path, backend_url: str | None) -> str:
    """Record the handles of the workspace `from_dir` belongs to in the manifest of `env_dir`.

    The commits are recorded by sha, under the saved workspace's own id; they reach that workspace through
    `artifact_link.py copy`. The corpus and doc-examples ids are recorded from their markers.
    """
    _require_yaml()
    ids = {kind: _read_marker(from_dir, MARKERS[kind]) for kind in ('corpus', 'doc_examples')}
    for kind, value in ids.items():
        if value is not None:
            _plain_id(value, MARKERS[kind])
    try:
        shas = read_id.shas(from_dir)
    except read_id.ConflictError as exc:
        raise Refused(f'{exc} The manifest was not written') from exc
    for kind, value in shas.items():
        if value is not None:
            _plain_sha(value, f'the {kind} commit')
    listed = _read_marker(from_dir, CORPUS_IDS)
    corpus_ids = [_plain_id(line.strip(), CORPUS_IDS) for line in listed.splitlines() if line.strip()] if listed else None
    bases_text = _read_marker(from_dir, KNOWLEDGE_BASES)
    try:
        bases = json.loads(bases_text) if bases_text else None
    except ValueError as exc:
        raise Refused(f'{KNOWLEDGE_BASES} is not JSON ({exc}); the manifest was not written') from exc
    if _has_manifest(env_dir):
        _manifest_of(env_dir)
    workspace = workspace_id_of(env_dir) if any(shas.values()) else None
    _manifest_module().write_manifest(
        env_dir,
        name=name,
        backend_url=backend_url,
        corpus_id=ids['corpus'],
        corpus_ids=corpus_ids,
        knowledge_bases=bases,
        doc_examples_set_id=ids['doc_examples'],
        workspace_id=workspace,
        env_sha=shas['env'],
        scenario_sha=shas['scenarios'],
        eval_sha=shas['evals'],
    )
    _WRITTEN.append(_label(env_dir / MANIFEST))
    markers = from_manifest(env_dir, env_dir)
    return f'id-file: wrote {env_dir / MANIFEST}; {markers.removeprefix("id-file: ")}'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='cmd', required=True)

    def add_workdir(p: argparse.ArgumentParser) -> None:
        p.add_argument('--workdir', help='the plurai_sim directory (default: $WORKDIR, else the resolver cascade)')

    m = sub.add_parser('minted', help="write the corpus id of an edit's `minted_id`")
    m.add_argument('answer', help='the answer as a JSON file, or - for stdin')
    m.add_argument('--replaces', help='a minted corpus: the corpus id the edit was made on')
    add_workdir(m)

    k = sub.add_parser('committed', help="write the commit sha an edit answer or a done generation job names")
    k.add_argument('answer', help='the answer as a JSON file, or - for stdin')
    k.add_argument('--kind', required=True, choices=list(artifact_address.SHA_KINDS))
    k.add_argument('--keep-fingerprints', action='store_true', help="a generation job: move the manifest keys and leave the inputs' fingerprints")
    k.add_argument('--backend-url', help="recorded in the workspace manifest's backend_url when a generation job rewrites it")
    add_workdir(k)

    x = sub.add_parser('cleared', help='drop the commit a workspace names for a kind, after that artifact was deleted')
    x.add_argument('--kind', required=True, choices=list(artifact_address.SHA_KINDS))
    x.add_argument('--sha', help='drop it only while the workspace still holds this commit')
    add_workdir(x)

    c = sub.add_parser('created', help="write the id of a finished upload")
    c.add_argument('answer', help='the upload result as a JSON file, or - for stdin')
    c.add_argument('--kind', required=True, choices=list(UPLOAD_KINDS))
    c.add_argument('--keep-fingerprints', action='store_true', help="move the manifest key and leave the inputs' fingerprints")
    c.add_argument('--backend-url', help="recorded in the workspace manifest's backend_url when the workdir holds one")
    add_workdir(c)

    f = sub.add_parser('from-manifest', help="write the corpus handles of a saved workspace's manifest")
    f.add_argument('--env-dir', required=True, type=Path)
    add_workdir(f)

    t = sub.add_parser('to-manifest', help="record the handles on disk in a saved workspace's manifest")
    t.add_argument('--env-dir', required=True, type=Path)
    t.add_argument('--name', required=True)
    t.add_argument('--backend-url')
    t.add_argument('--from-dir', type=Path, help='where the handles are (default: --workdir)')
    add_workdir(t)

    s = sub.add_parser('set', help='write a commit the user chose into the place the workspace holds its commits')
    s.add_argument('--kind', required=True, choices=list(artifact_address.SHA_KINDS))
    s.add_argument('sha', help='the commit sha the workspace should use')
    add_workdir(s)

    args = parser.parse_args(argv)
    own = args.cmd == 'to-manifest' and args.from_dir is not None
    workdir = args.from_dir if own else harness_fingerprint.resolve_workdir(args.workdir)
    try:
        if args.cmd == 'minted':
            line = minted(workdir, args.answer, args.replaces)
        elif args.cmd == 'committed':
            line = committed(workdir, args.answer, args.kind, args.backend_url, refresh=not args.keep_fingerprints)
        elif args.cmd == 'created':
            line = created(workdir, args.kind, args.answer, args.backend_url, refresh=not args.keep_fingerprints)
        elif args.cmd == 'cleared':
            line = clear_sha(workdir, args.kind, args.sha)
        elif args.cmd == 'set':
            line = apply_sha(workdir, args.kind, args.sha, refresh=False)
        elif args.cmd == 'from-manifest':
            line = from_manifest(workdir, args.env_dir)
        else:
            line = to_manifest(args.env_dir, args.name, workdir, args.backend_url)
    except (Refused, read_id.ConflictError, OSError, RuntimeError) as exc:
        tail = f'. Already written: {", ".join(_WRITTEN)}; the other copies still hold the old id. Fix the cause and run the same command again: it skips what is written' if _WRITTEN else ''
        print(f'ERROR(write_id_file): {exc}{tail}', file=sys.stderr)
        return 2
    print(line)
    return 0


if __name__ == '__main__':
    from _stdio import utf8_stdio

    utf8_stdio()
    sys.exit(main())
