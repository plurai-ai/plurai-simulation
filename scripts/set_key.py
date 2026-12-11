#!/usr/bin/env python3
"""The one name of a scenario set across the report scripts: `<workspace id>@<commit sha>`.

A scenario set that a workspace holds is a commit; the backend labels it `<workspace id>@<sha>` and reads it over
`/workspaces/<workspace id>/scenarios/<sha>`. The report scripts compare and cache sets by one opaque string, so they take this key and
ask here for its route.

    set_key.py print [--workdir DIR]      # the key of the scenarios the workdir names; exit 1 when it names none

Stdlib only.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import artifact_address  # noqa: E402 - sibling script: the workspace and sha rules

_COMMIT_KEY = re.compile(rf'(?P<workspace>[^@/\s]+)@(?P<sha>{artifact_address.SHA_HEX})\Z')


def commit_key(workspace_id: str, sha: str) -> str:
    """`<workspace id>@<sha>`, both parts checked against their rules."""
    return f'{artifact_address.check_workspace_id(workspace_id)}@{artifact_address.check_sha(sha)}'


def parse(key: object) -> tuple[str, str] | None:
    """`(workspace id, sha)` of a commit key, or None for any other string."""
    found = _COMMIT_KEY.fullmatch(key) if isinstance(key, str) else None
    if found is None or not artifact_address.is_workspace_id(found['workspace']):
        return None
    return found['workspace'], found['sha']


def _commit(key: str) -> tuple[str, str]:
    commit = parse(key)
    if commit is None:
        raise ValueError(f'{str(key)[:60]!r} is not a commit key (<workspace id>@<40-hex sha>)')
    return commit


def meta_route(key: str) -> str:
    """The REST path of the set's meta envelope. Raises ValueError for a string that is not a commit key."""
    workspace, sha = _commit(key)
    return f'/workspaces/{quote(workspace, safe="")}/scenarios/{sha}'


def file_route(key: str, path: str) -> str:
    """The REST path of one file of the set; `path` is percent-encoded here, its `/` kept."""
    return f'{meta_route(key)}/files/{quote(path)}'


def document_route(key: str, slot: str, rest: str) -> str:
    """The REST path of one binary document of a scenario: the documents route takes the set's label, `<workspace>@<sha>`."""
    _commit(key)
    return f'/documents/{quote(key, safe="@")}/{quote(slot)}/{quote(rest)}'


def canonical(value: object, workspace: str | None) -> str | None:
    """The one spelling two records of a scenario set are compared by; None for a value that is not text.

    A commit key is itself. A bare commit sha that sits in a workspace's own folder belongs to that workspace, so it takes the key
    `<workspace>@<sha>` when `workspace` is known. With no workspace to read it under, a key reads as its sha, so the two spellings
    still meet. Anything else (an id from before commits, an empty string) is returned as written.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    parsed = parse(text)
    if parsed is not None:
        return text if workspace else parsed[1]
    if workspace and artifact_address.SHA_PATTERN.match(text):
        return commit_key(workspace, text)
    return text


def detail_of(meta: dict) -> dict:
    """The `detail` block of a `get_artifact_meta` answer, or the answer itself when it carries none."""
    return meta['detail'] if isinstance(meta.get('detail'), dict) else meta


def _valid_sha(value: object) -> str | None:
    return value if isinstance(value, str) and artifact_address.SHA_PATTERN.match(value) else None


def identity_of_meta(meta: object) -> str | None:
    """What the suite's records name a set by: the commit sha an answer carries, or None."""
    if not isinstance(meta, dict):
        return None
    return _valid_sha(detail_of(meta).get('sha') or meta.get('sha'))


def of_meta(meta: object) -> str | None:
    """The key a `get_artifact_meta` answer names: the commit it was read at, or None."""
    sha = identity_of_meta(meta)
    if sha is None or not isinstance(meta, dict):
        return None
    workspace = detail_of(meta).get('workspace_id') or meta.get('workspace_id')
    return f'{workspace}@{sha}' if isinstance(workspace, str) and parse(f'{workspace}@{sha}') else None


def identity_of_diagnostics(detail: object) -> str | None:
    """The commit a `suite_diagnostics` job's `detail` is about (its `scenario_sha`), or None."""
    return _valid_sha(detail.get('scenario_sha')) if isinstance(detail, dict) else None


def of_workdir(workdir: Path) -> str | None:
    """The key of the scenarios the workdir names: its commit under its workspace id, or None when it names none."""
    import read_id  # noqa: PLC0415 - sibling script
    import workspace_id  # noqa: PLC0415 - sibling script: the one builder of the workspace id

    sha = read_id.committed_sha(workdir, 'scenarios')
    return commit_key(workspace_id.workspace_of(workdir), sha) if sha else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=['print'])
    parser.add_argument('--workdir')
    args = parser.parse_args(argv)
    import harness_fingerprint  # noqa: PLC0415 - sibling script: the resolver cascade
    import read_id  # noqa: PLC0415

    try:
        key = of_workdir(harness_fingerprint.resolve_workdir(args.workdir))
    except (read_id.ConflictError, ValueError) as exc:
        print(f'set_key: {exc}', file=sys.stderr)
        return 2
    if key is None:
        print('set_key: the workdir names no scenarios commit', file=sys.stderr)
        return 1
    print(key)
    return 0


if __name__ == '__main__':
    from _stdio import utf8_stdio

    utf8_stdio()
    raise SystemExit(main())
