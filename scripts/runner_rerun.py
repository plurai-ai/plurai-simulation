#!/usr/bin/env python3
"""Print the command that re-runs a recorded run into another directory, or refuse when the recording is stale.

    runner_rerun.py --workdir "$WORKDIR" --run <run-name> --out "$ART/runs/<run-name>-verify" [--only <scenario-id> ...]

`run_stage.sh` records the runner command of every run in `<workdir>/artifacts/runs/.<run-name>.runner_command`, quoted
the way `shlex` reads it and led by `PLURAI_OBSERVABILITY=<value>` when the run had one. This prints that command with
`--out` replaced, behind the run's launcher (`run_start.py --`, which starts it and returns at once; the run is then
waited on with `run_wait.sh`), ready to run, and above it the `export` line for the observability value.

The recording names the workspace, the scenario, eval and env commits and the mock service the run used. The SDK has no
rerun file of its own: the recorded command, with the address flags `run_address.py flags` printed when the run started, is
it. `/edit-scenarios`, `/edit-evals`, a regeneration and a redeploy move those commits in the workdir, and a re-run of the
old command would then score against commits, or talk to a mock, that the workdir no longer holds, so a recorded value that
differs from the workdir's current one is a refusal.

A subset re-run (`--only`) into an `--out` that already holds a run on another address is refused here in the SDK's words,
before anything starts: a merged summary would report rows of different commits as one run.

`--only` keeps the named scenarios and drops the other `--scenario-id` flags: a subset re-run, which proves only
that those scenarios now pass.

Exit codes: 0 the command · 1 no usable recording for this run · 2 a stale address or mock URL, a subset re-run into a
run on another address, or an `--only` id the run did not have.
"""

from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

#: Each flag the recording carries as a value, where the workdir holds the value now, and the refusal's label. A source that
#: starts with a dot is a file in the workdir; any other is a key of the workspace's address (`run_address.address`).
CHECKED_FLAGS = (
    ("--workspace-id", "workspace_id", "stale-address"),
    ("--scenario-sha", "scenario_sha", "stale-address"),
    ("--eval-sha", "eval_sha", "stale-address"),
    ("--env-sha", "env_sha", "stale-address"),
    ("--mock-service-url", ".mock_service_url", "stale-mock"),
)
OBSERVABILITY = "PLURAI_OBSERVABILITY="


def recording_path(workdir: Path, run: str) -> Path:
    return workdir / "artifacts" / "runs" / f".{run}.runner_command"


def _value(args: list[str], flag: str) -> str | None:
    for index, arg in enumerate(args):
        if arg == flag and index + 1 < len(args):
            return args[index + 1]
        if arg.startswith(flag + "="):
            return arg[len(flag) + 1 :]
    return None


def _without(args: list[str], flag: str) -> list[str]:
    """``args`` with ``flag`` and its value removed, in both spellings."""
    kept: list[str] = []
    skip = False
    for arg in args:
        if skip:
            skip = False
        elif arg == flag:
            skip = True
        elif not arg.startswith(flag + "="):
            kept.append(arg)
    return kept


def _scenario_ids(args: list[str]) -> list[str]:
    ids: list[str] = []
    for index, arg in enumerate(args):
        if arg == "--scenario-id" and index + 1 < len(args):
            ids.append(args[index + 1])
        elif arg.startswith("--scenario-id="):
            ids.append(arg[len("--scenario-id=") :])
    return ids


def _only(args: list[str], keep: list[str]) -> list[str]:
    """``args`` with every ``--scenario-id`` that is not in ``keep`` dropped, in both spellings."""
    rebuilt: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--scenario-id" and index + 1 < len(args):
            if args[index + 1] in keep:
                rebuilt += args[index : index + 2]
            index += 2
            continue
        if arg.startswith("--scenario-id="):
            if arg[len("--scenario-id=") :] in keep:
                rebuilt.append(arg)
            index += 1
            continue
        rebuilt.append(arg)
        index += 1
    return rebuilt


def _current(workdir: Path, name: str, held: dict[str, str]) -> str:
    """The value the workdir holds now: a key of its address `held` (`run_address.address`), or a file's content."""
    if not name.startswith("."):
        return held.get(name, "")
    path = workdir / name
    return path.read_text(encoding="utf-8").strip() if path.is_file() else ""


def _address_refusal(out: str, args: list[str]) -> str | None:
    """Why a subset re-run into `out` would merge rows of another address into the run there, else None.

    The SDK refuses the same merge at run time; asking here says it before a run is started.
    """
    import run_address  # noqa: PLC0415 - sibling script: the flag of each key of the address

    recorded = run_address.stamped(Path(out))
    if recorded is None:
        return None
    before = {key: value for key, value in recorded.items() if isinstance(value, str)}
    now = {key: value for key, flag in run_address.FLAGS.items() if (value := _value(args, flag))}
    if before == now:
        return None

    def spelled(address: dict[str, str]) -> str:
        return ", ".join(f"{key}={value}" for key, value in address.items()) or "ids only, no workspace or commits"

    return (
        f"{out} holds a run opened on {spelled(before)}, and this run is opened on {spelled(now)}; merging them would "
        "report rows of different commits as one run. Run the whole set in full (a fresh --out, or --replace), or name the "
        "same workspace and commits as that run"
    )


def rerun(workdir: Path, run: str, out: str, only: list[str]) -> tuple[int, str]:
    """``(exit code, text)``: the command lines on 0, the reason otherwise."""
    path = recording_path(workdir, run)
    if not path.is_file():
        return 1, f"no recorded runner command for run {run}: ask the user to run /simulation-run instead"
    text = path.read_text(encoding="utf-8")
    if "$'" in text:
        return 1, f"the recording for run {run} uses a quoting nothing reads back: ask the user to run /simulation-run instead"
    try:
        args = shlex.split(text)
    except ValueError:
        args = []
    exports = [f"export {OBSERVABILITY}{shlex.quote(arg[len(OBSERVABILITY) :])}" for arg in args[:1] if arg.startswith(OBSERVABILITY)]
    args = args[len(exports) :]
    if not args:
        return 1, f"the recording for run {run} does not parse: ask the user to run /simulation-run instead"
    import read_id  # noqa: PLC0415 - sibling scripts: the errors their readers raise
    import run_address  # noqa: PLC0415 - sibling script: the one reader of the address a run is started on
    import write_id_file  # noqa: PLC0415

    try:
        held = run_address.address(workdir)
    except (ValueError, OSError, read_id.ConflictError, write_id_file.Refused) as error:
        return 2, f"STOP(unreadable-address): {error}: ask the user to run /simulation-run instead"
    refusals: dict[str, list[str]] = {}
    for flag, source, label in CHECKED_FLAGS:
        try:
            current = _current(workdir, source, held)
        except (ValueError, OSError) as error:
            return 2, f"STOP(unreadable-address): {error}: ask the user to run /simulation-run instead"
        recorded = _value(args, flag) or ""
        if recorded != current:
            refusals.setdefault(label, []).append(
                f"{flag}: the run used {recorded or 'none'}, the workdir holds {current or 'none'} now"
            )
    if refusals:
        reason = "; ".join(f"STOP({label}): " + ", ".join(items) for label, items in refusals.items())
        return 2, reason + ": ask the user to run /simulation-run instead"
    if only:
        unknown = [name for name in only if name not in _scenario_ids(args)]
        if unknown:
            return 2, "STOP(unknown-scenario): the run did not have " + ", ".join(unknown)
        args = _only(args, only)
        if refused := _address_refusal(out, args):
            return 2, f"STOP(address): {refused}"
    command = shlex.join(["python3", str(Path(__file__).resolve().parent / "run_start.py"), "--", *_without(args, "--out"), "--out", out])
    return 0, "\n".join([*exports, command])


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--run", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--only", action="append", default=[])
    options = parser.parse_args(argv)
    code, text = rerun(options.workdir, options.run, options.out, options.only)
    print(text, file=sys.stdout if code == 0 else sys.stderr)
    return code


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _stdio import utf8_stdio

    utf8_stdio()
    sys.exit(main(sys.argv[1:]))
