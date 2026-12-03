#!/usr/bin/env python3
"""THE copy rules of a gap on the report — its title, its impact line, its tags and its fix order — in one place.

    gap_copy.py rules            # the title rule and the impact rule, as a writer follows them

A gap is one agent problem the report lists: a finding (``agent_findings.jsonl``), with its fix when ``fixes.md`` has one.
Every writer of its copy imports the rule text from here (the attribution reader's brief, ``record_finding.py``, the fix
plan's check), and every check of it is :func:`title_warnings` / :func:`impact_warnings` / :func:`fixes_warnings`:
warnings, never a refusal.

WHICH GAP CARRIES WHAT. All fields are optional, and a row written before they existed reads as before:

- a confirmed finding the scored run was read for: ``impact``, ``primary_eval``, ``severity_why`` (the writer's, kept on
  its store row), ``tags``, ``priority`` and ``fix_first`` (derived on the page row, ``scored_findings._page_row``);
- a potential finding: ``tags`` and ``priority``, and the ``primary_eval`` its row states;
- a qualification row (``preliminary_findings``): ``primary_eval`` (its check) and ``tags`` (that check's tag), no
  ``priority``: it is derived before a scored run orders anything;
- a failing check no gap claims: the page builds that gap itself and titles it by the check's ``failure_title``
  (``suite.json`` ``evals[]``), with no ``impact`` — nothing was read for it.

TAGS are never written by hand: a check carries one :data:`EVAL_TAGS` value (``suite.json`` ``evals[].tag``), and a gap's
``tags`` are its checks' tags, its primary check's first (:func:`gap_tags`). :func:`fix_priority` is the one fix order.
Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

TITLE_MAX_WORDS = 8
IMPACT_MAX_WORDS = 20
#: Urgency comes from the consequence, never from an adjective.
IMPACT_BANNED_WORDS = ('critical', 'severe', 'alarming', 'dangerous')
TITLE_RULE = (
    f'A title is at most {TITLE_MAX_WORDS} words and names the failure in general terms: what the agent does wrong, never '
    'the rule it should follow (a passing condition reads like praise). No tool names, ids, file paths, document or '
    'ticket numbers, amounts or persona names: those belong in the diagnosis and the fix.'
)
IMPACT_RULE = (
    f'An impact line is one sentence of at most {IMPACT_MAX_WORDS} words: the consequence for the end user or the business. '
    'It follows from the evidence read. Urgency comes from the consequence and how often it is seen, never from an '
    f'adjective: none of {", ".join(IMPACT_BANNED_WORDS)}.'
)
#: The one tag a check carries, in rank order: the order that breaks a tie between two tags and that orders fixes.
EVAL_TAGS = ('Security', 'Policy violation', 'Hallucination', 'Wrong action', 'Customer experience')
#: How many ready-to-fix gaps the report lists first.
FIX_FIRST = 3
SUITE_JSON = 'suite.json'

_WORD = re.compile(r'\S+')
_SNAKE = re.compile(r'\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b')
#: A path: two slashes or more, one slash with a file extension, or a bare source file name. "and/or" is none.
_PATH = re.compile(r'[\w.-]+/[\w.-]+/[\w./-]+|[\w.-]+/[\w-]+\.\w+|\b[\w-]+\.(?:py|ts|js|md|json|ya?ml|txt)\b')
_DIGIT = re.compile(r'\d')
_TOOLS_BLOCK = re.compile(r'(?m)^tools:[ \t]*\n(?P<body>(?:[ \t]+\S.*\n|[ \t]*\n)*)')
_TOOL_KEY = re.compile(r'(?m)^(?P<indent>[ \t]+)(?P<name>[A-Za-z_][\w.-]*):')
_ISSUE = re.compile(r'(?m)^## (?P<number>\d+)\.[ \t]*(?P<head>[^\n]*)')
_FINDING_LINE = re.compile(r'(?m)^[ \t]*-[ \t]*\*\*Finding:\*\*(?P<rest>[^\n]*)')
_AGENT_HOME = re.compile(r'home:\s*\**agent\b', re.I)


def words(text: str) -> int:
    return len(_WORD.findall(text))


def tool_names(workdir: Path) -> list[str]:
    """The agent's tool names: the keys of ``plurai.config.yaml``'s top-level ``tools:`` mapping, read as text (no YAML
    parser here). ``[]`` when the file or the block is not there."""
    for folder in (workdir, workdir.parent):
        try:
            text = (folder / 'plurai.config.yaml').read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
        block = _TOOLS_BLOCK.search(text)
        keys = list(_TOOL_KEY.finditer(block.group('body'))) if block else []
        if not keys:
            return []
        shallowest = min(len(k.group('indent')) for k in keys)
        return [k.group('name') for k in keys if len(k.group('indent')) == shallowest]
    return []


def title_warnings(title: str, tools: Collection[str] = ()) -> list[str]:
    """What a gap title gets wrong by :data:`TITLE_RULE`, each as one phrase; ``[]`` for a title that follows it."""
    out = []
    count = words(title)
    if count > TITLE_MAX_WORDS:
        out.append(f'runs {count} words, past {TITLE_MAX_WORDS}')
    named = sorted(tool for tool in tools if tool and re.search(rf'(?<![\w-]){re.escape(tool)}(?![\w-])', title, re.I))
    if named:
        out.append(f'names the tool {", ".join(named)}')
    elif _SNAKE.search(title) or '`' in title:
        out.append('names an id')
    if _PATH.search(title):
        out.append('names a file path')
    if _DIGIT.search(title):
        out.append('carries a number (an id or an amount)')
    return out


def impact_warnings(impact: str) -> list[str]:
    """What an impact line gets wrong by :data:`IMPACT_RULE`, each as one phrase; ``[]`` for a line that follows it."""
    out = []
    count = words(impact)
    if count > IMPACT_MAX_WORDS:
        out.append(f'runs {count} words, past {IMPACT_MAX_WORDS}')
    banned = [word for word in IMPACT_BANNED_WORDS if re.search(rf'\b{word}\b', impact, re.I)]
    if banned:
        out.append(f'uses {", ".join(banned)}: say the consequence instead')
    return out


def fixes_warnings(text: str, rows: Mapping[str, Mapping[str, Any]], tools: Collection[str] = (), *, unfiled: bool = True) -> list[str]:
    """The fix plan's copy problems, one line each: an issue title off :data:`TITLE_RULE`, an agent issue with no filed
    finding on its ``Finding:`` line (``unfiled``; off, an issue that names no filed finding draws no advice at all),
    and a filed finding with no ``impact`` or one off :data:`IMPACT_RULE`. ``rows`` is the findings store by id. Advice
    only."""
    out: list[str] = []
    starts = list(_ISSUE.finditer(text))
    for match, end in zip(starts, [*(m.start() for m in starts[1:]), len(text)]):
        number, section = match.group('number'), text[match.start():end]
        named = _FINDING_LINE.search(section)
        filed = [fid for fid in (re.findall(r'`(agent\.[\w.:-]+)`', named.group('rest')) if named else []) if fid in rows]
        if not filed and not unfiled:
            continue
        title = match.group('head').split('·')[0].strip()
        out.extend(f'fix {number}\'s title {title!r} {problem}' for problem in title_warnings(title, tools))
        if not _AGENT_HOME.search(section):
            continue
        if not filed:
            out.append(f'fix {number} names no filed finding on a `Finding:` line: record its finding (record_finding.py) so the '
                       'report can show its impact and its place in the fix order')
            continue
        impact = str(rows[filed[0]].get('impact') or '').strip()
        if not impact:
            out.append(f'fix {number}\'s finding {filed[0]} has no impact line: record one (record_finding.py --impact)')
        out.extend(f'fix {number}\'s finding {filed[0]} impact {problem}' for problem in impact_warnings(impact))
    return out


def _suite_evals(workdir: Path) -> list[Mapping[str, Any]]:
    try:
        doc = json.loads((workdir / 'artifacts' / SUITE_JSON).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    rows = doc.get('evals') if isinstance(doc, Mapping) else None
    return [row for row in rows or [] if isinstance(row, Mapping) and row.get('id')] if isinstance(rows, list) else []


def eval_tags(workdir: Path) -> dict[str, str]:
    """``{check id: its tag}`` off the workdir's ``artifacts/suite.json`` ``evals[]``, a value outside :data:`EVAL_TAGS`
    left out; ``{}`` when the file is not there, cannot be read, or tags no check."""
    return {str(row['id']): row['tag'] for row in _suite_evals(workdir) if row.get('tag') in EVAL_TAGS}


def every_eval_tagged(workdir: Path) -> bool:
    """Whether EVERY check of the suite carries a tag: only then does the tag rank order gaps (:func:`fix_priority`). A
    suite tagged in part would rank a gap by which of its checks happened to be tagged, so it orders as an untagged one."""
    rows = _suite_evals(workdir)
    return bool(rows) and all(row.get('tag') in EVAL_TAGS for row in rows)


def gap_tags(evals: Sequence[str], tags: Mapping[str, str]) -> list[str]:
    """A gap's tags: the tags of its checks (``evals``, its primary check first), deduplicated in that order."""
    return list(dict.fromkeys(tags[e] for e in evals if e in tags))


def tag_rank(tags: Sequence[str]) -> int:
    """The rank of a gap's highest tag (:data:`EVAL_TAGS`); a gap with no tag ranks after every tagged one."""
    return min((EVAL_TAGS.index(t) for t in tags if t in EVAL_TAGS), default=len(EVAL_TAGS))


def fix_priority(tier: int, severity: int, tags: Sequence[str], seen_once: bool, hits: int, order: int) -> tuple[int, int, int, bool, int, int]:
    """THE fix order's sort key, smallest first: the gap's tier (confirmed, confirmed while calibrating, potential), its
    severity rank, its highest tag (:func:`tag_rank`), the gaps one conversation shows after the rest, the conversations
    that show it (most first), then its place in the findings file. With no tags given the tag rank is one value for
    every gap, so the order is the one the tier, severity and reach alone give: a caller passes tags only for a suite
    whose every check is tagged (:func:`every_eval_tagged`)."""
    return (tier, severity, tag_rank(tags), seen_once, -hits, order)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=('rules',))
    parser.parse_args(argv)
    print(f'{TITLE_RULE}\n{IMPACT_RULE}')
    return 0


if __name__ == '__main__':
    from _stdio import utf8_stdio

    utf8_stdio()
    sys.exit(main())
