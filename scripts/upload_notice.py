#!/usr/bin/env python3
"""The notice the user reads before the scan's first upload, and the check that holds that upload until it was shown.

    upload_notice.py show  --dir D --backend URL NAME...   # print the notice for the named files; record what it listed
    upload_notice.py check --dir D --backend URL NAME...   # exit 0 only if the recorded notice listed these exact bytes
                                                           # for this backend

The notice names each file that will be uploaded with its size, the backend it goes to, and the public page that
says how Plurai handles that data. The skill says it in chat as printed, then runs the upload in a later call. That
upload starts with `check`, so no byte leaves before a notice for those bytes and that backend was printed: a file
missing from the notice, one whose bytes changed since, or another backend is refused. `check` leaves the record in
place, so a retry of a failed upload with the same bytes needs no second notice; the next `show` replaces it.

Every file a notice lists is uploaded, so a header comment in one of them that says the file is not uploaded, or stays
on this machine, is false. The notice names each such line in a `WARNING` line under the files. The file is left as it
is: the same words can be true of something else the file mentions. Only the header is read (the comment lines before
the first other line; in Markdown, only `<!-- -->` comments): the same words further down describe the agent's own
data, not the file.

NAME is a file name relative to D, inside it. An absent file is left off the notice and passes the check, as the upload
leaves it out too; a file that appears after the notice is refused.

Exit codes: 0 done; 2 usage (a NAME with a path); 3 refused (no file to list, or no matching notice; the reason is on
stderr, nothing is printed on stdout). Stdlib only, on the Python 3.9 floor.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

#: The public page that says what Plurai receives and how it is handled. The notice links it on every scan.
DATA_HANDLING_URL = 'https://github.com/plurai-ai/plurai-simulation/blob/main/docs/data-and-privacy.md'
RECORD_FILE = '.upload_notice.json'
_NAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]*')
#: A header line that says the file stays on this machine. It only draws a warning, so a true line that matches it
#: (about a key the file names, say) costs one line on the notice and nothing else.
_LOCAL_CLAIM = re.compile(
    r"\b(?:not|never|isn't|aren't)\s+(?:be\s+)?(?:uploaded|sent)\b"
    r"|\b(?:never|not|doesn't|don't)\s+leaves?\b"
    r'|\b(?:stays?|kept|remains?)\s+(?:local|on\s+(?:this|your)\s+machine)\b'
    r'|\blocal[- ](?:use[- ])?only\b'
    r"|\b(?:do\s+not|don't|never)\s+upload\b",
    re.IGNORECASE,
)


class Refusal(Exception):
    def __init__(self, message: str, code: int = 3) -> None:
        super().__init__(message)
        self.code = code


def _names(names: list[str]) -> list[str]:
    for name in names:
        parts = name.split('/')
        if not all(_NAME.fullmatch(part) for part in parts):
            raise Refusal(f'not a file name inside the folder: {name!r}', 2)
    return names


def _header(name: str, text: str) -> list[str]:
    """The comment lines a file opens with: `<!-- -->` blocks in Markdown (a `#` line there is a heading), `#` lines
    elsewhere, after an optional YAML `---` marker."""
    markdown = name.endswith('.md')
    lines: list[str] = []
    in_html = False
    for line in text.splitlines():
        stripped = line.strip()
        if in_html or (markdown and stripped.startswith('<!--')):
            lines.append(stripped)
            in_html = '-->' not in stripped
        elif not markdown and stripped.startswith('#'):
            lines.append(stripped)
        elif not markdown and stripped == '---' and not lines:
            continue
        elif stripped:
            break
    return lines


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise Refusal(f'the notice record {path} cannot be removed ({exc.strerror})') from None


def _present(directory: Path, names: list[str]) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    for name in names:
        try:
            found[name] = (directory / name).read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as exc:
            raise Refusal(f'{name} cannot be read ({exc.strerror})') from None
    return found


def _size(count: int) -> str:
    if count < 1024:
        return f'{count} B'
    if count < 1024 * 1024:
        return f'{count / 1024:.1f} KB'
    return f'{count / (1024 * 1024):.1f} MB'


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _local_claims(files: dict[str, bytes]) -> list[tuple[str, str]]:
    """Each header line of ``files`` that says its file stays on this machine, with the file's name."""
    return [
        (name, line)
        for name, data in files.items()
        for line in _header(name, data.decode('utf-8', errors='replace'))
        if _LOCAL_CLAIM.search(line)
    ]


def render(files: dict[str, bytes], backend: str) -> str:
    width = max(len(name) for name in files)
    return '\n'.join(
        [
            'Uploading to Plurai now:',
            *(f'  {name.ljust(width)}  {_size(len(data))}' for name, data in files.items()),
            f'  to: {backend}',
            f'  how Plurai handles this data: {DATA_HANDLING_URL}',
            *(f'  WARNING: {name} says {line!r} in its header; the whole file is uploaded.' for name, line in _local_claims(files)),
        ]
    )


def _write_record(path: Path, record: dict) -> None:
    try:
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix='.tmp')
    except OSError as exc:
        raise Refusal(f'the notice record cannot be written in {path.parent} ({exc.strerror})') from None
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(record, handle)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def show(directory: Path, backend: str, names: list[str]) -> str:
    names = _names(names)
    record_path = directory / RECORD_FILE
    _unlink(record_path)
    files = _present(directory, names)
    if not files:
        raise Refusal(f'none of {", ".join(names)} is in {directory}: nothing to upload, so no notice')
    _write_record(record_path, {'backend': backend, 'files': {name: _sha(data) for name, data in files.items()}})
    return render(files, backend)


def check(directory: Path, backend: str, names: list[str]) -> None:
    names = _names(names)
    record_path = directory / RECORD_FILE
    try:
        record = json.loads(record_path.read_text(encoding='utf-8'))
        shown: dict[str, str] = dict(record['files'])
        shown_backend = record['backend']
    except (OSError, ValueError, KeyError, TypeError):
        raise Refusal('no upload notice was shown for this upload; run `upload_notice.py show` first') from None
    if shown_backend != backend:
        raise Refusal(f'the upload notice named {shown_backend}, not {backend}; show the notice again for this backend')
    for name, data in _present(directory, names).items():
        if name not in shown:
            raise Refusal(f'{name} was not on the upload notice; show the notice again with it listed')
        if _sha(data) != shown[name]:
            raise Refusal(f'{name} changed after the upload notice was shown; show the notice again')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    show_cmd = sub.add_parser('show')
    show_cmd.add_argument('--dir', required=True, type=Path)
    show_cmd.add_argument('--backend', required=True)
    show_cmd.add_argument('names', nargs='+')
    check_cmd = sub.add_parser('check')
    check_cmd.add_argument('--dir', required=True, type=Path)
    check_cmd.add_argument('--backend', required=True)
    check_cmd.add_argument('names', nargs='+')
    args = parser.parse_args(argv)
    try:
        if args.command == 'show':
            print(show(args.dir, args.backend, args.names))
        else:
            check(args.dir, args.backend, args.names)
    except Refusal as refusal:
        print(f'upload_notice: REFUSED — {refusal}', file=sys.stderr)
        return refusal.code
    return 0


if __name__ == '__main__':
    # Run under `python3 -I`, which leaves the script's own folder off `sys.path`.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _stdio import utf8_stdio

    utf8_stdio()
    sys.exit(main())
