"""The address of the artifacts a workspace names: a workspace id and one commit sha per kind.

A saved workspace names its env, scenario set and eval set by commit. The names below are the wire spelling the SDK reads
from the manifest (`plurai.env.yaml`) and the backend's history tools take; nothing in the plugin spells them another way.

* the manifest of a named workspace holds `workspace_id`, `scenario_sha`, `eval_sha` and `env_sha`;
* the default workspace (no `plurai_sim/envs/`) holds each sha in a marker file beside `.workspace_id`, and all three
  markers are committed through the managed ignore block;
* a mock runs one commit of an env at `/mock/<workspace_id>/<env_sha>/`, and a health call there starts it.

Stdlib only.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Final
from urllib.parse import quote

if TYPE_CHECKING:
    from typing import TypeGuard

WORKSPACE_KEY: Final = 'workspace_id'
SCENARIO_KEY: Final = 'scenario_sha'
EVAL_KEY: Final = 'eval_sha'
ENV_KEY: Final = 'env_sha'

#: Every key of the address, in the order the manifest holds them.
ADDRESS_KEYS: Final = (WORKSPACE_KEY, SCENARIO_KEY, EVAL_KEY, ENV_KEY)

#: The marker file and the manifest key that hold the commit of each kind.
SHA_KINDS: Final = {
    'scenarios': ('.scenario_sha', SCENARIO_KEY),
    'evals': ('.eval_sha', EVAL_KEY),
    'env': ('.env_sha', ENV_KEY),
}

#: The kind each marker file and each manifest key of `SHA_KINDS` names.
KIND_OF_MARKER: Final = {marker: kind for kind, (marker, _key) in SHA_KINDS.items()}
KIND_OF_KEY: Final = {key: kind for kind, (_marker, key) in SHA_KINDS.items()}

#: The kinds, in the order a walk over them imports, copies and prints.
KINDS: Final = ('env', 'scenarios', 'evals')

#: A commit sha: the full lowercase form the backend names commits by. `SHA_HEX` is the fragment other patterns embed.
SHA_HEX: Final = r'[0-9a-f]{40}'
SHA_PATTERN: Final = re.compile(SHA_HEX + r'\Z')

def plain_name(body: str, *, head: str, limit: int) -> re.Pattern[str]:
    """The pattern of one plain name: one character of the class `head`, then characters of the class `body`, `limit` in all, and nothing
    after. The one builder behind every id the plugin sends or puts in a path."""
    return re.compile(f'[{head}][{body}]{{0,{limit - 1}}}\\Z')


#: A workspace id is one plain name: a letter or digit, then letters, digits, `.`, `_` and `-`, at most 128, with no `..`. The Plurai
#: backend applies the same rule to every history call and is its source of truth; this copy is the one plugin rule. A value from a
#: manifest is checked against it before it is sent anywhere or put in a URL.
WORKSPACE_PATTERN: Final = plain_name('A-Za-z0-9._-', head='A-Za-z0-9', limit=128)

#: The id a backend artifact holds (a corpus, a bundle, an unlinked scenario set): a workspace id without the `.`.
ID_PATTERN: Final = plain_name('A-Za-z0-9_-', head='A-Za-z0-9', limit=128)

#: The bench id minted into `plurai_sim/.workspace_id`: one path-safe segment, at most 64.
BENCH_ID_PATTERN: Final = plain_name('A-Za-z0-9_-', head='A-Za-z0-9_-', limit=64)

_MOCK_ROUTE: Final = '/mock'
#: A mock path: the workspace segment, and the commit segment when it is a full sha (a path without one is an id-addressed mock).
_MOCK_ADDRESS: Final = re.compile(rf'/mock/(?P<workspace>[^/?#]+)(?:/(?P<sha>{SHA_HEX})(?:[/?#]|$))?')

#: A mock path with a commit, as a pattern fragment for a text scan: `/mock/<workspace id>/<env commit sha>`, then an optional `/`.
#: Looser than `WORKSPACE_PATTERN` on purpose: a scan that redacts must also catch a path the rule would refuse.
COMMIT_MOCK_FRAGMENT: Final = rf'{_MOCK_ROUTE}/[\w.-]+/{SHA_HEX}(?![0-9a-f])/?'


def is_workspace_id(value: object) -> TypeGuard[str]:
    """Whether `value` is a plain workspace name (the backend's rule, see `WORKSPACE_PATTERN`)."""
    return isinstance(value, str) and WORKSPACE_PATTERN.fullmatch(value) is not None and '..' not in value


def check_workspace_id(value: object) -> str:
    """`value` when it is a plain workspace name; else ValueError naming the rule."""
    if not is_workspace_id(value):
        raise ValueError(
            f'workspace_id {str(value)[:60]!r} is not a plain name: use letters, digits, ".", "_" and "-" (at most 128, not starting with a separator)'
        )
    return value


def check_sha(value: object) -> str:
    """`value` when it is a full lowercase commit sha; else ValueError."""
    if not isinstance(value, str) or SHA_PATTERN.match(value) is None:
        raise ValueError(f'sha {str(value)[:60]!r} is not a full commit sha (40 lowercase hex digits)')
    return value


def mock_path(workspace_id: str, sha: str) -> str:
    """The server-relative address of the mock that runs commit `sha` of the workspace's env.

    Both segments are checked against their rules and then percent-encoded, so no value can add a path segment, a query or a fragment.
    """
    return f'{_MOCK_ROUTE}/{quote(check_workspace_id(workspace_id), safe="")}/{quote(check_sha(sha), safe="")}/'


#: The file in a workdir that holds the URL of the mock the workspace's env runs at.
MOCK_URL_FILE: Final = '.mock_service_url'


def read_mock_url(workdir: Path) -> str:
    """The mock URL the workdir holds; empty when there is none or the file cannot be read."""
    try:
        return (workdir / MOCK_URL_FILE).read_text(encoding='utf-8').strip()
    except (OSError, UnicodeDecodeError):
        return ''


def write_mock_url(workdir: Path, url: str) -> None:
    """Replace the workdir's mock URL file whole."""
    import grounding_files  # sibling script: the atomic write, imported where it is used

    grounding_files.write_atomic(workdir / MOCK_URL_FILE, url)


def mock_url(server_url: str, workspace_id: str, sha: str) -> str:
    """The absolute URL of that mock: the whole backend base, then its path."""
    return server_url.rstrip('/') + mock_path(workspace_id, sha)


def mock_address_of(url: str | None) -> tuple[str, str] | None:
    """`(workspace_id, sha)` when `url` carries a commit-addressed mock path, else None (another URL, nothing)."""
    match = _mock_match(url)
    return (match.group('workspace'), match.group('sha')) if match and match.group('sha') else None


def mock_id_of(url: str | None) -> str | None:
    """The segment after `/mock/` when `url` is an id-addressed mock path (no commit): the id of the env it runs, else None."""
    match = _mock_match(url)
    return match.group('workspace') if match and not match.group('sha') else None


def _mock_match(url: str | None) -> re.Match[str] | None:
    """The first mock path of `url` that names a commit, else the first mock path at all (a backend base may itself hold a `/mock/` segment)."""
    found = list(_MOCK_ADDRESS.finditer(url)) if url else []
    return next((m for m in found if m.group('sha')), found[0] if found else None)


def stale_mock(url: str | None, *, env_sha: str | None) -> str | None:
    """Why the mock behind `url` is not the env commit the workspace names, or None when it is (or the URL names no mock).

    A mock path that names another commit than `env_sha`, or no commit at all, is stale. A workspace with no env commit has no
    mock to compare with.
    """
    named = _mock_match(url)
    if named is None or not env_sha:
        return None
    if named.group('sha') is None:
        return f'.mock_service_url names mock {named.group("workspace")}, which is not a commit; the workspace names env commit {env_sha}'
    if named.group('sha') == env_sha:
        return None
    return f'.mock_service_url names commit {named.group("sha")}, the workspace names env commit {env_sha}'
