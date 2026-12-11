"""Which generation of backend answers: one that names artifacts by commit, or one built before that.

A backend publishes the argument contract of its tools in `GET /client-contracts`, block `generate_scenarios_arguments`. A backend
that holds the history of an artifact takes the commit of what a generation builds on (`sha`, `env_sha`, `eval_sha`); one built before
names the same things by id (`eval_set_id`, `env_id`, ...) and has no `import_artifact` and no workspace routes. This plugin does not work
against it, and says so in one place, `older_backend_text`.

The capability is what decides, not a version number: a dev backend or a test fixture may publish any floor. An answer that carries no
argument contract, or one that is not a list of names, is no verdict: `predates_history` returns None and the caller goes on.

The request is the one `backend_check.py` makes: the stamped, pin-guarded opener, the session's bearer, one GET. `backend_check.py` (Step 0
of every skill) and `artifact_link.py ensure` both ask `predates_history`.

Stdlib only.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'hooklib'))

import _client_handshake  # noqa: E402 - the plugin's own version
import _no_redirect  # noqa: E402 - the opener that stamps the client header and follows no redirect
import url_guard  # noqa: E402 - the one answer to "may the bearer go to this URL"

#: The block and the arguments of `generate_scenarios_start` that only a backend naming artifacts by commit takes.
ARGUMENTS_BLOCK = 'generate_scenarios_arguments'
COMMIT_ARGUMENTS = ('sha', 'env_sha', 'eval_sha')
CONTRACTS_PATH = '/client-contracts'
#: One small read; a backend that does not answer inside it is left to the call that needs it.
TIMEOUT = 15
_MAX_BODY = 4 * 1024 * 1024


def predates_history(body: Any) -> bool | None:  # noqa: ANN401 - whatever JSON the backend answered
    """True when the backend that gave `body` names artifacts by id, False when it takes commits, None when `body` publishes no argument contract."""
    try:
        arguments = body['blocks'][ARGUMENTS_BLOCK]['value']['arguments']
    except (KeyError, TypeError):
        return None
    if not isinstance(arguments, list):
        return None
    return not all(name in arguments for name in COMMIT_ARGUMENTS)


def older_backend_text() -> str:
    """What a customer reads when the backend is older than this plugin: what is wrong and the two things to do."""
    version = _client_handshake.plugin_version()
    return (
        f'This Plurai backend is older than this plugin: plugin {version} needs a backend that keeps the history of your artifacts, and this one was built before that.\n'
        'Wait until your backend is upgraded, or use plugin 1.1, which works with it. Nothing in your folder was changed.'
    )


def read() -> dict | None:
    """The backend's contracts answer, or None when there is no usable login, no answer, or an answer that is not a JSON object."""
    base = url_guard.server_url()
    token = url_guard.bearer(base) if base else ''
    if not base or not url_guard.may_send(base, token):
        return None
    headers = {'Accept': 'application/json', **({'Authorization': f'Bearer {token}'} if token else {})}
    request = urllib.request.Request(f'{base}{CONTRACTS_PATH}', method='GET', headers=headers)
    try:
        with _no_redirect.OPENER.open(request, timeout=TIMEOUT) as response:  # noqa: S310 - checked against the pinned backend above
            answer = json.loads(response.read(_MAX_BODY).decode('utf-8', 'replace'))
    except Exception:  # noqa: BLE001 - no answer is no verdict: the call that needs the backend reports it
        return None
    return answer if isinstance(answer, dict) else None


def older_backend() -> bool:
    """Whether the backend this session talks to publishes the id form of its arguments."""
    return predates_history(read()) is True
