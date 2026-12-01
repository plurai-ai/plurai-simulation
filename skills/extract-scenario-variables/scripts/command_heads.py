#!/usr/bin/env python3
"""The slash-command heads a skill-shaped agent runs, each with its skill's own `argument-hint`.

`scenario_variables.yaml`'s `command_heads` (`{"/<skill-name>": "<argument-hint>"}`) tells the scenario generator
which stage is a command line the simulated user sends exactly as written: a stage that is one line opening with a
declared head, whose arguments fit the hint, is sent unchanged; one that wraps the head in other words is sent back
to be split. This reads it off typed data only, with no model:

    plurai.config.yaml  a skill-shaped `agent.framework` (`claude_agent_sdk` or `claude-skill`, in any spelling
                        `host_effects.framework_id` folds to one of them) and an `agent.module` or `agent.skill_source`
                        naming a skill or command file (`.claude/skills/<name>/SKILL.md`, `skills/<name>/SKILL.md`,
                        `.claude/commands/<name>.md`, `commands/<name>.md`) give the head `/<name>`;
    that file           its frontmatter `argument-hint` is the head's hint (read as YAML; an unquoted `[...]` hint,
                        which YAML reads as a list or cannot parse, is read off its raw line).

A head whose file declares no `argument-hint` (or cannot be read or decoded) is left out; any other agent declares none.

Usage:
    python command_heads.py <workdir> [--json]

Prints the `command_heads:` block to write (nothing to write when it is empty). Exit 0 always (it reports); 2 when
the workdir does not exist.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

#: The framework ids (:func:`framework_id`) of a skill-shaped agent: a Claude Code skill run by the Agent SDK, or a
#: plugin skill / command the setup declares `claude-skill`.
SKILL_FRAMEWORKS = frozenset({'claude_agent_sdk', 'claude_skill'})
#: The config keys that name the skill file: `module` (the current scan), `skill_source` (the plugin-skill setup, and an
#: earlier scan's name).
SKILL_PATH_KEYS = ('module', 'skill_source')
_NAME = r'(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)'
#: A skill file (its directory name is the command) or a command file (its stem is the command), in a project's
#: `.claude/` or a plugin's own root.
SKILL_FILES = (
    re.compile(rf'(?:^|/)(?:\.claude/)?skills/{_NAME}/SKILL\.md$'),
    re.compile(rf'(?:^|/)(?:\.claude/)?commands/{_NAME}\.md$'),
)
#: The frontmatter's closing fence: a line that is `---` alone.
_FENCE = re.compile(r'^---[ \t]*\r?$', re.M)
#: The raw `argument-hint:` line, for a value YAML reads as a list or cannot parse.
_RAW_HINT = re.compile(r'^argument-hint:[ \t]*(?P<value>.+?)[ \t]*\r?$', re.M)
#: A byte-order mark a file may open with.
_BOM = chr(0xFEFF)


def _yaml() -> Any:
    import yaml  # noqa: PLC0415 - the verifier's own dependency; imported where it is needed

    return yaml


def framework_id(declared: str) -> str:
    """``host_effects.framework_id``: the part before any ` · ` qualifier, normalised, so `Claude Agent SDK`,
    `claude-agent-sdk` and `claude_agent_sdk · ClaudeSDKClient` read as one id. The same fold inline when this file runs
    copied out of the plugin."""
    try:
        scripts = str(Path(__file__).resolve().parents[3] / 'scripts')
        if scripts not in sys.path:
            sys.path.append(scripts)
        from host_effects import framework_id as fold  # noqa: PLC0415 - repo script, optional at runtime
    except ImportError:
        return '_'.join(declared.split('·', 1)[0].strip().lower().replace('-', ' ').split())
    return fold(declared)


def argument_hint(skill_md: str) -> str | None:
    """The ``argument-hint`` the file's frontmatter declares, whitespace-folded, or None. Read as YAML (a list value is
    joined with spaces); a value YAML reads as a list (``argument-hint: [message]``) or a frontmatter it cannot parse
    (``argument-hint: [pr] [priority]``) falls back to the raw line, one pair of matching quotes stripped."""
    text = skill_md.lstrip(_BOM).lstrip()
    first, newline, rest = text.partition('\n')
    if first.strip() != '---' or not newline:
        return None
    fence = _FENCE.search(rest)
    if fence is None:
        return None
    head = rest[:fence.start()]
    try:
        front = _yaml().safe_load(head)
    except Exception:  # noqa: BLE001 - frontmatter YAML cannot parse: the raw line below decides
        front = None
    hint = front.get('argument-hint') if isinstance(front, dict) else None
    if isinstance(hint, str) and hint.strip():
        return ' '.join(hint.split())
    raw = _RAW_HINT.search(head)
    if raw is not None:
        value = raw.group('value')
        if len(value) >= 2 and value[0] == value[-1] and value[0] in '\'"':
            value = value[1:-1]
        if value.split():
            return ' '.join(value.split())
    if isinstance(hint, list):
        joined = ' '.join(str(part) for part in hint if str(part).strip())
        return ' '.join(joined.split()) or None
    return None


def command_heads(workdir: Path) -> dict[str, str]:
    """``{"/<name>": hint}`` for a skill-shaped agent (:data:`SKILL_FRAMEWORKS`, a skill or command file named under
    :data:`SKILL_PATH_KEYS`), read from ``<workdir>/plurai.config.yaml`` and that file (relative to the agent root, the
    directory above the workdir). Empty for any other agent, an unreadable config, or a file with no hint."""
    try:
        doc = _yaml().safe_load((workdir / 'plurai.config.yaml').read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001 - an unreadable config declares nothing
        return {}
    agent = doc.get('agent') if isinstance(doc, dict) else None
    if not isinstance(agent, dict) or framework_id(str(agent.get('framework') or '')) not in SKILL_FRAMEWORKS:
        return {}
    heads: dict[str, str] = {}
    for key in SKILL_PATH_KEYS:
        path = str(agent.get(key) or '').strip()
        found = next((m for pattern in SKILL_FILES if (m := pattern.search(path))), None)
        if not found or f'/{found.group("name")}' in heads:
            continue
        skill = Path(path) if Path(path).is_absolute() else workdir.resolve().parent / path
        try:
            hint = argument_hint(skill.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:  # unreadable or undecodable: that head declares nothing (warn-only)
            print(f'WARNING: command_heads: {skill} could not be read ({type(exc).__name__}); /{found.group("name")} is left out',
                  file=sys.stderr)
            hint = None
        if hint:
            heads[f'/{found.group("name")}'] = hint
    return heads


def render(heads: dict[str, str]) -> str:
    """The block to write into `scenario_variables.yaml` (block style), or '' when there is nothing to write."""
    if not heads:
        return ''
    return 'command_heads:\n' + ''.join(f'  {json.dumps(head)}: {json.dumps(hint, ensure_ascii=False)}\n' for head, hint in sorted(heads.items()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('workdir', help='the plurai_sim workdir (the agent root is the directory above it)')
    parser.add_argument('--json', action='store_true', help='print {command_heads} as JSON')
    args = parser.parse_args(argv)
    workdir = Path(args.workdir)
    if not workdir.is_dir():
        print(f'ERROR: {workdir} is not a directory', file=sys.stderr)
        return 2
    heads = command_heads(workdir)
    if args.json:
        print(json.dumps({'command_heads': heads}, ensure_ascii=False))
        return 0
    print(render(heads).rstrip('\n') or 'no command heads: leave `command_heads` out')
    return 0


if __name__ == '__main__':
    sys.path.append(str(Path(__file__).resolve().parents[3] / 'scripts'))
    from _stdio import utf8_stdio

    utf8_stdio()
    sys.exit(main())
