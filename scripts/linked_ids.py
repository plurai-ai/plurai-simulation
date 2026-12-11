"""The commits the ids of a workspace became, kept where its old runs are, and the reading of a run made before the update through them.

A run that plugin 1.1 made records the ids of the sets it measured and no commit. `artifact_link.py ensure` imports every set id that a
run folder in `<workdir>/artifacts/runs/` names, beside the ids the workspace holds, and records each answer in
`<workdir>/artifacts/linked_ids.json`:

    {"schema": "plurai-linked-ids/1", "workspace_id": W,
     "ids":     {"scenarios": {<id>: <sha>}, "evals": {<id>: <sha>}, "env": {<id>: <sha>}},
     "refused": {"scenarios": {<id>: {"reason": R, "asked_at": <epoch seconds>}}, ...},
     "runs_read": {<run folder name>: {"signature": {"runs/<name>/run_summary.json": [size, mtime_ns], ...}, "names": [[kind, id], ...]}}}

The file sits beside the runs it explains and follows their lifetime (the managed ignore block leaves `artifacts/` out of git). Reading a
run is offline: `of_run` looks its ids up there and never calls the backend, so `run_address.py of-run` answers on a machine with no login.
`runs_read` keeps, for each run folder, the size and modification time of the files read and the ids they named, so a repeat `ensure`
opens no run file; a new or changed folder is read again. A refusal is asked again once it is older than `RETRY_AFTER_SECONDS`, from the ids kept here. The backend's import is idempotent, so a lost file is rebuilt by running `ensure` again.

WHAT A 1.1 RUN NAMES. The eval set is `eval_set_state.eval_set_id` in `run_summary.json`: the set the run was launched against. `run.json`
and `suite_diagnostics.json` name an eval set too, and a real run's three files can name three different sets, so the two are read only
when the summary names none. The scenario set is `detail.scenario_set_id` in `suite_diagnostics.json`;
a run that was never diagnosed names it only by the first eight characters, in `run_name` (`run-scenarios-<eight>-...`) and in its scenario
names (`..._scenarios_<eight>_...`). Those eight characters name a set when exactly one set the suite or the workspace holds starts with
them. A run whose files name the scenario set by a label alone names none, and its address cannot be built.

Stdlib only.
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import artifact_address  # noqa: E402 - sibling script: the kinds, the id and sha patterns, the address keys

FILE = 'linked_ids.json'
#: How long a refusal of an old id is kept before the backend is asked again. A refusal can end by itself (an edit session closes, a job
#: finishes), so it is retried; the day bounds the calls for refusals that never end.
RETRY_AFTER_SECONDS = 24 * 60 * 60
SCHEMA = 'plurai-linked-ids/1'
#: The label of each kind a run can name, as the customer reads it.
LABELS = {'scenarios': 'scenario set', 'evals': 'eval set', 'env': 'env'}
_NAME_PREFIX = re.compile(r'(?:^run-scenarios-|_scenarios_)([0-9a-f]{8})(?:-|_)')


class RunIds(NamedTuple):
    """What a run's files name: the full ids, and the eight characters of a scenario set when no file holds the full id."""

    evals: str | None
    scenarios: str | None
    scenarios_prefix: str | None


def path(artifacts: Path) -> Path:
    return artifacts / FILE


def load(artifacts: Path) -> dict:
    """The record in `artifacts`, with every key present; a file that is missing or unreadable reads as empty (the next `ensure` rebuilds it)."""
    empty: dict = {'schema': SCHEMA, 'workspace_id': '', 'ids': {}, 'refused': {}, 'runs_read': {}}
    try:
        document = json.loads(path(artifacts).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return empty
    if not isinstance(document, dict) or document.get('schema') != SCHEMA:
        return empty
    for key in ('ids', 'refused', 'runs_read'):
        if not isinstance(document.get(key), dict):
            document[key] = {}
    if not isinstance(document.get('workspace_id'), str):
        document['workspace_id'] = ''
    return document


def save(artifacts: Path, document: dict) -> None:
    import grounding_files  # noqa: PLC0415 - sibling script: the atomic write

    grounding_files.write_atomic(path(artifacts), json.dumps(document, indent=1, sort_keys=True) + '\n')


def sha_of(document: dict, kind: str, artifact_id: str) -> str | None:
    found = document['ids'].get(kind, {}).get(artifact_id) if isinstance(document['ids'].get(kind), dict) else None
    return found if isinstance(found, str) and artifact_address.SHA_PATTERN.match(found) else None


def _refusal(document: dict, kind: str, artifact_id: str) -> dict | None:
    entries = document['refused'].get(kind)
    found = entries.get(artifact_id) if isinstance(entries, dict) else None
    if isinstance(found, str):  # a reason with no time is older than any day
        return {'reason': found, 'asked_at': 0.0}
    return found if isinstance(found, dict) and isinstance(found.get('reason'), str) else None


def reason_of(document: dict, kind: str, artifact_id: str) -> str | None:
    found = _refusal(document, kind, artifact_id)
    return found['reason'] if found else None


def is_due(document: dict, kind: str, artifact_id: str, now: float) -> bool:
    """Whether `artifact_id` should be asked of the backend now: not linked, and either never refused or refused more than a day ago."""
    if sha_of(document, kind, artifact_id) is not None:
        return False
    found = _refusal(document, kind, artifact_id)
    if found is None:
        return True
    asked = found.get('asked_at')
    return not isinstance(asked, (int, float)) or now - asked >= RETRY_AFTER_SECONDS


def known_ids(document: dict, kind: str) -> list[str]:
    ids = document['ids'].get(kind)
    return sorted(ids) if isinstance(ids, dict) else []


def record(document: dict, kind: str, artifact_id: str, sha: str) -> None:
    """Note that `artifact_id` was linked as `sha`; a refusal recorded earlier for it goes."""
    document['ids'].setdefault(kind, {})[artifact_id] = sha
    document['refused'].get(kind, {}).pop(artifact_id, None)


def refuse(document: dict, kind: str, artifact_id: str, reason: str, now: float | None = None) -> None:
    """Note that the backend refused `artifact_id` for `reason` just now (the reason and the time are replaced)."""
    document['refused'].setdefault(kind, {})[artifact_id] = {'reason': reason, 'asked_at': time.time() if now is None else now}


# --- what a run's files name ----------------------------------------------------------------------------------------------------------


def _json(path_: Path) -> dict:
    try:
        document = json.loads(path_.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def _id(value: object) -> str | None:
    return value if isinstance(value, str) and artifact_address.ID_PATTERN.match(value) else None


def run_ids(run_dir: Path) -> RunIds:
    """The ids a run made by plugin 1.1 names (see the module docstring); each None when no file of the run names it."""
    summary, run, diagnostics = _json(run_dir / 'run_summary.json'), _json(run_dir / 'run.json'), _json(run_dir / 'suite_diagnostics.json')
    detail = diagnostics.get('detail') if isinstance(diagnostics.get('detail'), dict) else {}
    state = summary.get('eval_set_state') if isinstance(summary.get('eval_set_state'), dict) else {}
    evals = _id(state.get('eval_set_id')) or _id(run.get('eval_set_id')) or _id(detail.get('eval_set_id'))
    scenarios = _id(detail.get('scenario_set_id'))
    prefix = None
    if scenarios is None:
        names = [str(summary.get('run_name') or ''), *(str(name) for name in (summary.get('scenarios') if isinstance(summary.get('scenarios'), dict) else {}))]
        prefix = next((found.group(1) for name in names if (found := _NAME_PREFIX.search(name))), None)
    return RunIds(evals, scenarios, prefix)


def suite_record_ids(workdir: Path) -> dict[str, list[str]]:
    """Every scenario set, eval set and env id `artifacts/suite_state.json` records, in the order the phases landed them."""
    document = _json(workdir / 'artifacts' / 'suite_state.json')
    phases = document.get('phases') if isinstance(document.get('phases'), list) else []
    recorded: list[dict] = [phase['ids'] for phase in phases if isinstance(phase, dict) and isinstance(phase.get('ids'), dict)]
    recorded.append(document.get('ids') if isinstance(document.get('ids'), dict) else {})
    found: dict[str, list[str]] = {'scenarios': [], 'evals': [], 'env': []}
    for ids in recorded:
        for key, kind in (('scenario_set', 'scenarios'), ('eval_set', 'evals'), ('env', 'env')):
            if (value := _id(ids.get(key))) is not None and value not in found[kind]:
                found[kind].append(value)
    return found


def full_scenario_id(prefix: str | None, candidates: Iterable[str]) -> str | None:
    """The one candidate that starts with `prefix`; None when there is none or more than one."""
    if not prefix:
        return None
    matches = {candidate for candidate in candidates if candidate.startswith(prefix)}
    return matches.pop() if len(matches) == 1 else None


def scenario_candidates(workdir: Path, document: dict, held: Iterable[str] = ()) -> list[str]:
    """The scenario set ids a prefix is matched against: those the suite record names, those already linked, and those the workspace holds."""
    return list(dict.fromkeys([*suite_record_ids(workdir)['scenarios'], *known_ids(document, 'scenarios'), *held]))


#: The files of a run folder `wanted` reads, and the one beside the runs the prefix match reads.
_RUN_FILES = ('run_summary.json', 'run.json', 'suite_diagnostics.json')


def _signature(artifacts: Path, run: Path) -> dict[str, list[int]]:
    """`{file: [size, mtime_ns]}` of the files read for `run` (those that exist), from `stat` alone."""
    found: dict[str, list[int]] = {}
    for name, path_ in ((f'runs/{run.name}/{file}', run / file) for file in _RUN_FILES):
        try:
            info = path_.stat()
        except OSError:
            continue
        found[name] = [info.st_size, info.st_mtime_ns]
    try:
        info = (artifacts / 'suite_state.json').stat()
        found['suite_state.json'] = [info.st_size, info.st_mtime_ns]
    except OSError:
        pass
    return found


class Scanned(NamedTuple):
    """One run folder read: the signature of the files read, and the `(kind, id)` pairs it names."""

    signature: dict[str, list[int]]
    names: list[tuple[str, str]]


def wanted(workdir: Path, document: dict, held: Iterable[str] = (), now: float | None = None) -> tuple[dict[str, list[str]], dict[str, Scanned]]:
    """`({kind: ids}, {run name: Scanned})`: the eval and scenario set ids that the runs of `workdir` made before commits name and that are due
    (`is_due`), in run order, and the run folders read to find them.

    A run folder whose files match the signature `document` kept for it (`mark_read`) is not opened: the ids it names are kept beside the
    signature. A run that stamped its address names no id.
    """
    import run_address  # noqa: PLC0415 - sibling script, imported where used: it imports this module

    now = time.time() if now is None else now
    artifacts = workdir / 'artifacts'
    candidates = scenario_candidates(workdir, document, held)
    found: dict[str, list[str]] = {'scenarios': [], 'evals': []}
    scanned: dict[str, Scanned] = {}
    try:
        folders = sorted(p for p in (artifacts / 'runs').iterdir() if p.is_dir())
    except OSError:
        return found, scanned
    for folder in folders:
        signature = _signature(artifacts, folder)
        kept = document['runs_read'].get(folder.name)
        if isinstance(kept, dict) and kept.get('signature') == signature and isinstance(kept.get('names'), list):
            names = [(kind, value) for kind, value in (tuple(pair) for pair in kept['names'] if isinstance(pair, list) and len(pair) == 2) if kind in found]
        else:
            names = []
            if run_address.run_address(folder) is None:
                ids = run_ids(folder)
                for kind, value in (('evals', ids.evals), ('scenarios', ids.scenarios or full_scenario_id(ids.scenarios_prefix, candidates))):
                    if value is not None:
                        names.append((kind, value))
            scanned[folder.name] = Scanned(signature, names)
        for kind, value in names:
            if value not in found[kind] and is_due(document, kind, value, now):
                found[kind].append(value)
    return found, scanned


def mark_read(document: dict, scanned: dict[str, Scanned]) -> bool:
    """Keep the signature and the ids of each scanned run; True when `document` changed."""
    changed = False
    for name, run in scanned.items():
        entry = {'signature': run.signature, 'names': [list(pair) for pair in run.names]}
        if document['runs_read'].get(name) != entry:
            document['runs_read'][name] = entry
            changed = True
    return changed


# --- reading one run -------------------------------------------------------------------------------------------------------------------


def of_run(run_dir: Path, artifacts: Path, command: str) -> tuple[dict[str, str] | None, list[str]]:
    """`(address, [])` for a run made before the update whose sets were linked; `(None, problems)` otherwise, one sentence per set that cannot be named.

    `command` is what the customer runs to link what is not linked yet. The address holds the workspace id, `eval_sha` and `scenario_sha`.
    """
    document = load(artifacts)
    ids = run_ids(run_dir)
    scenario = ids.scenarios or full_scenario_id(ids.scenarios_prefix, scenario_candidates(artifacts.parent, document))
    shas: dict[str, str] = {}
    problems: list[str] = []
    unnamed = False
    for kind, value in (('evals', ids.evals), ('scenarios', scenario)):
        label = LABELS[kind]
        if value is None:
            unnamed = True
            problems.append(f'the run records no {label} id in any file')
        elif (sha := sha_of(document, kind, value)) is not None:
            shas[kind] = sha
        elif (why := reason_of(document, kind, value)) is not None:
            problems.append(f'the {label} {value} was not linked: {why}')
        else:
            problems.append(f'the {label} {value} is not linked yet; run {command}')
    if unnamed:
        problems.append("the run's own report files are untouched and read as they were; a new run is the way to get diagnostics for this suite")
    if problems or not document['workspace_id']:
        return None, problems or [f'its sets are not linked yet; run {command}']
    return {artifact_address.WORKSPACE_KEY: document['workspace_id'], artifact_address.EVAL_KEY: shas['evals'], artifact_address.SCENARIO_KEY: shas['scenarios']}, []
