#!/usr/bin/env python3
"""The user's scenario asks and set-wide guidance, kept on disk so every scenario generation sends all of them.

    scenario_asks.py add --ask "a customer disputes a charge older than 90 days" [--ask "..." ...]
    scenario_asks.py add --guidance "every persona writes in short, informal messages" [--guidance "..." ...]
    scenario_asks.py drop --ask "<text>" | drop --guidance "<text>"
    scenario_asks.py list
    scenario_asks.py args [--interest "<the call's interest text>"]
    scenario_asks.py record-result <job_status.json | dataset_metadata.json | ->

Run it through `plurai-in-workdir`, which exports `$WORKDIR`; `--workdir DIR` names the directory instead.

WHY A LEDGER. The backend keeps no memory of what a user asked for between jobs, so a regeneration composed from
the session's memory loses every ask the session forgot. The ledger is `$WORKDIR/.scenario_asks.json`:

    {"asks": [{"text": "...", "status": "open" | "delivered"}], "guidance": [{"text": "..."}]}

* An ASK is one specific scenario the user wants. Every `generate_scenarios_start` sends the list `args` prints as
  `scenario_asks`: open asks first, then delivered ones, so an ask not yet delivered is never starved by one that
  was. `hooklib/regen_gate.py` denies a call that leaves out any ask `args` would send.
* GUIDANCE is a set-wide style or constraint. It has no argument of its own: `args` appends each guidance line to the
  call's `interest` text (a line already in it is not repeated), so every author reads it as operator steering.
* `record-result` reads the job's `dataset_metadata.scenario_asks` rows. It marks each of the user's asks the set
  delivered (seated on a slot, and its scenario shipped) and prints every one it did not deliver, with
  the reason. A row the backend lifted from `interest` is printed on one line and changes nothing. An ask only ever
  moves from open to delivered here; removing it (`drop`) is how the user retires one.

A missing ledger is an empty one. A ledger that cannot be read or parsed is an ERROR, never an empty ledger: nothing
here rewrites a file it could not read, so a damaged ledger is reported, not wiped.

Stdlib only, and importable by `hooklib/regen_gate.py`, which runs on the harness's Python (3.9 and up): nothing here
may need a newer one.

Exit codes: 0 done · 2 usage, or a ledger or input that cannot be read · 3 `record-result` on a job that carries
no `scenario_asks` rows (nothing is marked).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Optional

LEDGER_NAME = '.scenario_asks.json'
OPEN = 'open'
DELIVERED = 'delivered'
INTEREST = 'interest'

EXIT_USAGE = 2
EXIT_NO_ROWS = 3


class LedgerError(Exception):
    """The ledger, or a file handed to `record-result`, cannot be read or does not have the expected shape."""


def normalize(text: str) -> str:
    """The comparison key of an ask: NFKC, case-folded, whitespace collapsed. The backend compares asks the same way."""
    return ' '.join(unicodedata.normalize('NFKC', str(text)).casefold().split())


def ledger_path(workdir: Path) -> Path:
    return Path(workdir) / LEDGER_NAME


def load(path: Path) -> dict:
    """The ledger at ``path``; an empty one when the file does not exist. Raises ``LedgerError`` otherwise."""
    path = Path(path)
    if not path.exists():
        return {'asks': [], 'guidance': []}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise LedgerError(f'{path}: cannot be read as JSON ({exc})') from exc
    if not isinstance(data, dict) or not isinstance(data.get('asks', []), list) or not isinstance(data.get('guidance', []), list):
        raise LedgerError(f'{path}: expected an object whose "asks" and "guidance" are lists')
    return {'asks': data.get('asks', []), 'guidance': data.get('guidance', [])}


def save(path: Path, ledger: dict) -> None:
    """Write atomically through a temp file unique to this writer: a crash mid-write leaves the previous ledger."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(json.dumps(ledger, indent=2, ensure_ascii=False) + '\n')
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def open_asks(ledger: dict) -> list:
    return [a['text'] for a in ledger['asks'] if a.get('status', OPEN) == OPEN]


def ordered_asks(ledger: dict) -> list:
    """Every ask's text, open asks first, then delivered ones, each group in the order it was added."""
    return open_asks(ledger) + [a['text'] for a in ledger['asks'] if a.get('status', OPEN) != OPEN]


def missing_asks(ledger: dict, sent: Any) -> list:
    """The asks ``args`` would send that a call's ``scenario_asks`` value does not carry."""
    carried = {normalize(s) for s in sent if isinstance(s, str)} if isinstance(sent, list) else set()
    return [text for text in ordered_asks(ledger) if normalize(text) not in carried]


def compose_interest(interest: Optional[str], guidance: list) -> Optional[str]:
    """``interest`` with each guidance entry appended unless its every line is already a whole line of the text;
    None when both are empty."""
    base = (interest or '').strip()
    lines = [base] if base else []
    seen = {normalize(line) for line in base.splitlines() if line.strip()}
    for entry in guidance:
        text = entry['text'].strip()
        keys = [normalize(line) for line in text.splitlines() if line.strip()]
        if keys and not all(key in seen for key in keys):
            lines.append(text)
            seen.update(keys)
    return '\n'.join(lines) or None


def build_args(ledger: dict, interest: Optional[str] = None) -> dict:
    """The two values a `generate_scenarios_start` call takes from the ledger."""
    return {'scenario_asks': ordered_asks(ledger), 'interest': compose_interest(interest, ledger['guidance'])}


def add(ledger: dict, kind: str, text: str) -> bool:
    """Add an ask or a guidance line; False when an equal one (by ``normalize``) is already there."""
    text = text.strip()
    key = 'asks' if kind == 'ask' else 'guidance'
    if any(normalize(e['text']) == normalize(text) for e in ledger[key]):
        return False
    ledger[key].append({'text': text, 'status': OPEN} if key == 'asks' else {'text': text})
    return True


def drop(ledger: dict, kind: str, text: str) -> str:
    """Remove the entry equal to ``text`` (by ``normalize``); returns the removed text. Raises ``KeyError``."""
    entries = ledger['asks' if kind == 'ask' else 'guidance']
    for i, entry in enumerate(entries):
        if normalize(entry['text']) == normalize(text):
            return entries.pop(i)['text']
    raise KeyError(f'no {kind} matches {text!r}')


# --- record-result -----------------------------------------------------------------------------------------------------


def find_rows(payload: Any) -> Optional[list]:
    """The ``scenario_asks`` rows in a job_status envelope (``detail.dataset_metadata``) or a bare ``dataset_metadata``."""
    if not isinstance(payload, dict):
        return None
    detail = payload.get('detail')
    metadata = detail.get('dataset_metadata') if isinstance(detail, dict) else payload
    rows = metadata.get('scenario_asks') if isinstance(metadata, dict) else None
    return rows if isinstance(rows, list) else None


def row_outcome(row: dict) -> tuple:
    """(delivered, reason) for one row. Delivered: seated, and its scenario (``scenario``, the shipped folder) shipped."""
    if not row.get('seated'):
        return False, 'not seated: no slot for it (more asks than scenarios, or a bundle path that seats no ask)'
    if not row.get('scenario'):
        return False, 'seated, but its scenario did not ship'
    return True, ''


def auditor_doubt(row: dict) -> str:
    """The backend auditor's note when it judged a delivered ask's scenario off-target; '' otherwise. Information only."""
    if row.get('enacted') is not False:
        return ''
    drift = (row.get('drift') or '').strip()
    return f'the backend auditor thinks {row["scenario"]} may not enact it' + (f': {drift}' if drift else '')


def record_result(ledger: dict, rows: list) -> dict:
    """Apply a job's rows to ``ledger`` and report them.

    Returns ``{'delivered': [text], 'missed': [(text, reason)], 'earlier': [text], 'check': [(text, note)],
    'interest': [(text, delivered, reason)]}``. ``check`` are delivered asks the backend auditor doubted (still delivered);
    ``delivered`` / ``missed`` are the user's asks (the call's rows, plus open ledger asks the job did not report);
    ``earlier`` are asks an earlier set already delivered that this set did not deliver again — not a miss;
    ``interest`` are the rows the backend lifted from ``interest``, which the ledger does not take.
    """
    by_key = {normalize(a['text']): a for a in ledger['asks']}
    result: dict = {'delivered': [], 'missed': [], 'earlier': [], 'check': [], 'interest': []}
    reported = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('text'), str) or not row['text'].strip():
            continue
        text, key = row['text'], normalize(row['text'])
        ok, reason = row_outcome(row)
        if row.get('source') == INTEREST:
            result['interest'].append((text, ok, reason))
            continue
        if key in reported:
            continue
        reported.add(key)
        if ok and key in by_key:
            by_key[key]['status'] = DELIVERED
        if ok:
            result['delivered'].append(text)
            if doubt := auditor_doubt(row):
                result['check'].append((text, doubt))
        elif by_key.get(key, {}).get('status') == DELIVERED:
            result['earlier'].append(text)
        else:
            result['missed'].append((text, reason))
    for text in open_asks(ledger):
        if normalize(text) not in reported:
            result['missed'].append((text, 'not in this job: the call did not send it, or the backend did not report it'))
    return result


# --- CLI ---------------------------------------------------------------------------------------------------------------


def _workdir(arg: Optional[str]) -> Path:
    value = arg or os.environ.get('WORKDIR') or os.environ.get('PLURAI_DIR')
    if not value:
        raise LedgerError('no workdir: run this through plurai-in-workdir, or pass --workdir')
    path = Path(value)
    if not path.is_dir():
        raise LedgerError(f'the workdir {path} is not a directory')
    return path


def _read_payload(source: str) -> Any:
    try:
        text = sys.stdin.read() if source == '-' else Path(source).read_text(encoding='utf-8')
        return json.loads(text)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise LedgerError(f'{source}: cannot be read as JSON ({exc})') from exc


def _print_list(ledger: dict) -> None:
    asks, guidance = ledger['asks'], ledger['guidance']
    print(f'ASKS {len(asks)} ({len(open_asks(ledger))} open)')
    for entry in asks:
        print(f'  [{entry.get("status", OPEN)}] {entry["text"]}')
    print(f'GUIDANCE {len(guidance)}')
    for entry in guidance:
        print(f'  {entry["text"]}')


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='scenario_asks.py', description=__doc__.split('\n\n')[0])
    parser.add_argument('--workdir', help='defaults to $WORKDIR (plurai-in-workdir exports it)')
    sub = parser.add_subparsers(dest='command', required=True)

    p_add = sub.add_parser('add', help='record asks and guidance lines (each flag repeats)')
    p_add.add_argument('--ask', action='append', default=[], help='one specific scenario the user asked for, in their words')
    p_add.add_argument('--guidance', action='append', default=[], help='a set-wide style or constraint for every scenario')

    p_drop = sub.add_parser('drop', help='remove an ask or a guidance line, by its text')
    which = p_drop.add_mutually_exclusive_group(required=True)
    which.add_argument('--ask', help='the ask to remove')
    which.add_argument('--guidance', help='the guidance line to remove')

    sub.add_parser('list', help='print the asks and the guidance')

    p_args = sub.add_parser('args', help='print the scenario_asks and interest values for generate_scenarios_start')
    p_args.add_argument('--interest', help="the interest text the call would carry without the ledger's guidance")

    p_rec = sub.add_parser('record-result', help="mark the asks a finished scenarios job delivered")
    p_rec.add_argument('source', help='the job_status JSON, its dataset_metadata, or - for stdin')
    return parser


def _write(path: Path, ledger: dict) -> bool:
    try:
        save(path, ledger)
    except OSError as exc:
        print(f'scenario_asks: cannot write {path} ({exc}); the ledger is unchanged.', file=sys.stderr)
        return False
    return True


def _cmd_add(path: Path, ledger: dict, asks: list, guidance: list) -> int:
    items = [('ask', t) for t in asks] + [('guidance', t) for t in guidance]
    if not items:
        print('scenario_asks: add needs at least one --ask or --guidance', file=sys.stderr)
        return EXIT_USAGE
    if any(not text.strip() for _, text in items):  # every item is checked before any is written
        print('scenario_asks: an --ask or --guidance text is empty. Nothing was added.', file=sys.stderr)
        return EXIT_USAGE
    lines = [f'{"ADDED" if add(ledger, kind, text) else "ALREADY"} {kind}: {text.strip()}' for kind, text in items]
    if any(line.startswith('ADDED') for line in lines) and not _write(path, ledger):
        return EXIT_USAGE
    print('\n'.join(lines))
    return 0


def _cmd_drop(path: Path, ledger: dict, args: argparse.Namespace) -> int:
    kind = 'ask' if args.ask is not None else 'guidance'
    try:
        removed = drop(ledger, kind, args.ask if kind == 'ask' else args.guidance)
    except KeyError as exc:
        print(f'scenario_asks: {exc.args[0]}', file=sys.stderr)
        return EXIT_USAGE
    if not _write(path, ledger):
        return EXIT_USAGE
    print(f'DROPPED {kind}: {removed}')
    return 0


def _cmd_record(path: Path, ledger: dict, rows: list) -> int:
    before = json.dumps(ledger, sort_keys=True)
    result = record_result(ledger, rows)
    if json.dumps(ledger, sort_keys=True) != before and not _write(path, ledger):
        return EXIT_USAGE
    delivered, missed = result['delivered'], result['missed']
    print(f'DELIVERED {len(delivered)} of {len(delivered) + len(missed)} ask(s) in this set')
    if result['earlier']:
        print(f'ALREADY DELIVERED by an earlier set, not repeated here: {len(result["earlier"])} ask(s)')
    for text, reason in missed:
        print(f'NOT DELIVERED: {text} ({reason})')
    for text, note in result['check']:
        print(f'CHECK: {text} ({note})')
    for text, ok, reason in result['interest']:
        print(f'FROM INTEREST, not recorded: {text} ({"delivered" if ok else reason})')
    return 0


def main(argv: Optional[list] = None) -> int:
    args = _parser().parse_args(argv)
    try:
        path = ledger_path(_workdir(args.workdir))
        rows = find_rows(_read_payload(args.source)) if args.command == 'record-result' else None
    except LedgerError as exc:
        print(f'scenario_asks: {exc}', file=sys.stderr)
        return EXIT_USAGE
    try:
        ledger = load(path)
    except LedgerError as exc:
        print(f'scenario_asks: {exc}. Fix or remove the file; nothing was changed.', file=sys.stderr)
        return EXIT_USAGE
    if args.command == 'list':
        _print_list(ledger)
        return 0
    if args.command == 'args':
        print(json.dumps(build_args(ledger, args.interest), ensure_ascii=False))
        return 0
    if args.command == 'add':
        return _cmd_add(path, ledger, args.ask, args.guidance)
    if args.command == 'drop':
        return _cmd_drop(path, ledger, args)
    if rows is None:
        print(
            'scenario_asks: the job carries no scenario_asks rows (job not done, an older backend, or no ledger '
            'published). Nothing was marked; every ask stays as it was.',
            file=sys.stderr,
        )
        return EXIT_NO_ROWS
    return _cmd_record(path, ledger, rows)


if __name__ == '__main__':
    sys.path.append(str(Path(__file__).resolve().parent))
    from _stdio import utf8_stdio

    utf8_stdio()
    sys.exit(main())
