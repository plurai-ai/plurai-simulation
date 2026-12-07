# Install on Cursor CLI

This page takes you from nothing to a running simulation flow on Cursor CLI, and says what is not the same as on
Claude Code. The flows are the same: `simulation-scan-agent`, `simulation-generate-suite`, `simulation-run` and
`simulation-fixes`, each started by typing its name with a slash. The README describes them.

The plugin installs from the same marketplace as on Claude Code. Cursor CLI reads its own manifest
(`.cursor-plugin/plugin.json`) and its own hook file (`hooks/cursor.json`); both are generated and ship with the plugin,
and the install needs no edit. What is the same on Copilot CLI and Codex CLI (the token, the backend url, the Step 0 checks, headless runs,
privacy) is on [install-shared.md](install-shared.md), and this page links to it.

The Cursor editor is not supported. It reads the same plugin files, so it may load the plugin, but no editor session has
been run and nothing here describes how the guards behave in it. This page is for Cursor CLI only.

## Requirements

- macOS or Linux. Windows is not covered: the plugin writes no workspace hook file there.
- Cursor CLI, signed in (`agent login`). Measured on 2026.11.22-e9042b2; a newer version is unverified until this line
  changes.
- A system `python3` that is 3.9 or newer. Cursor CLI runs every hook as `python3`, and it resolves that name from the
  system, not the first `python3` on your shell's PATH. A virtualenv or a version manager does not change which
  interpreter runs the hooks. On macOS the one that ships with the system is 3.9.
- A Plurai backend token, exported as `PLURAI_TOKEN` or saved once with `scripts/plurai_login.py` ([the backend token](install-shared.md#the-backend-token)).

## Install

If you use Claude Code with this plugin enabled, Cursor CLI imports that copy on its own, and it already works: the
skills, the hooks and the backend tools load with no step of your own, and the copy updates through Claude Code. Do not
install it a second time. Two copies in one session run every hook twice, and a flow refuses to start and says so.

Otherwise, install it natively. Cursor CLI has no install subcommand: you add the marketplace on the command line, then
install from the plugin page of the TUI.

```bash
agent plugin marketplace add plurai-ai/plurai-plugins
agent
```

In the TUI, type `/plugins`, open the plugin page, choose the Plurai plugin and pick "Install for you (user scope)", or
the project scope for one project only.

The marketplace is added to the account Cursor CLI is signed in to, so another machine signed in to the same account
lists it too. `agent plugin marketplace list` shows it, and `agent plugin marketplace remove plurai-plugins` removes it.

## Launch

Start Cursor CLI in your agent's project with the flag that approves the plugin's MCP server:

```bash
agent --approve-mcps
```

The first start in a folder asks "Trust this workspace". Choose it once: the plugin's hooks and its MCP server need
nothing more than that trust. The plugin's own guard still previews every upload under `.plurai/uploads/` before it
leaves your machine, with or without the flag.

The flag approves the server so that its tools load. It does not answer the prompt Cursor CLI shows before each call:
see [Approval prompts](#approval-prompts).

### Before the first launch in a workspace (optional)

To have the plugin's prompt and turn-end hooks in the first session of a workspace, run this once before the first
`agent` start there. It writes the workspace hook file ([below](#the-workspace-hook-file)) that the start hook writes:

```bash
python3 <plugin root>/hooklib/cursor_hook_file.py prepare <workspace>
agent --plugin-dir <plugin root> --approve-mcps     # with a native install: agent --approve-mcps
```

Skipping it is fine, but the first session in a new workspace then runs without turn-end checks and the second one has
them. Run the step above, and the first session has them too.

### Approval prompts

Without `--force`, Cursor CLI asks before each backend tool call and before each shell command that is not on its
allowlist, whether or not you passed `--approve-mcps`. The flow asks often: in one measured run, `/simulation-run`
followed by `/simulation-fixes` asked about 60 times. A hook cannot approve for you: the plugin's guards run first and
can refuse a command, but a command they let through still asks. The choices:

| Prompt | Choice | What it allows |
|---|---|---|
| Run this MCP tool? | Run (once) | this one call; the next call asks again |
| | Allowlist MCP Tool | this tool, without asking, from then on; the tool's name carries an id that depends on how the plugin was installed, so the allowlist entry is yours to read and keep |
| | Reject & propose changes | nothing runs; the model is told to propose something else |
| | Skip | nothing runs |
| Run this command? | Run (once) | this one command |
| | Add the command to the allowlist | commands of that kind, without asking |
| | Run Everything | every shell command from then on in the session, except the ones Cursor CLI's own deny list names |
| | Skip & tell the agent what to do instead | nothing runs; the model reads what you type |

"Allowlist MCP Tool" and "Add the command to the allowlist" stop the prompt for that tool or kind of command, and Run
Everything stops the shell-command prompts for the rest of the session. `--force` (or `--yolo`) starts a session in that
mode; the [headless line](#headless-runs) carries it, because nobody is there to answer. This page does not measure
whether Run Everything or `--force` also covers the plugin's MCP calls. Launch with `--approve-mcps` as well, so the
plugin's server loads; it does not stop `Run this MCP tool?`.

## Connect to the backend

Cursor CLI has no default backend address. Give the plugin the token in one of two ways:

```bash
export PLURAI_URL=<backend url> PLURAI_TOKEN=<your token>    # both, in the environment that launches Cursor CLI
agent --approve-mcps
```

```bash
python3 <plugin root>/scripts/plurai_login.py --url <backend url>   # once, in a terminal of your own
```

The plugin's MCP server is the MCP bridge, and Cursor CLI starts it with `PLURAI_URL` and `PLURAI_TOKEN` from the
environment that launched `agent`. A variable exported after launch does not reach it. Set both or neither: a
`PLURAI_TOKEN` without `PLURAI_URL` is an error that names the missing variable (and the saved login it will not be
combined with, when one is saved), so the token never goes to a backend you did not name; with neither variable the saved login applies.
A `PLURAI_URL` alone is the saved login's own url (it takes the saved token), a loopback url (a local backend, no
token), or an error. What the login command saves, who can read the token and how the MCP bridge behaves with no token are in
[the backend token](install-shared.md#the-backend-token). A self-hosted or local backend needs the pair exported; the
url rules and the `one backend` check are in [A non-default backend](install-shared.md#a-non-default-backend).

## Check the install

Every flow checks the install in its Step 0, before it does anything, and stops with one line per problem,
`flow-window: NOT READY (<check>): <what to fix>`. The checks that apply on Cursor CLI are `hooks`, `backend tools`,
`backend`, `window` and `hook file`, and a flow also stops when two copies of the plugin run in one session; each line names its fix,
and [Step 0 checks](install-shared.md#step-0-checks) lists them.

The plugin was measured on Cursor CLI build `2026.11.22-e9042b2`. A session that runs another build is not stopped: Step 0
prints one line, `flow-window: WARN (cursor build)`, once in that session. It names the build the session reports and says
that behaviour may differ.

## The workspace hook file

Cursor CLI starts a plugin's prompt and turn-end hooks (`beforeSubmitPrompt` and `stop`) only when a hook file of yours has
an entry for the event. The plugin's own entries do not count. Without them nothing records your answer to a gate and nothing
judges a flow's final report.

So the plugin's start hook adds the entries itself, to `.cursor/hooks.json` in the workspace you started `agent` in:

```json
{
  "version": 1,
  "hooks": {
    "beforeSubmitPrompt": [{ "command": "true" }],
    "stop": [{ "command": "true" }]
  }
}
```

- **What the entries do.** `true` runs nothing. The entry only makes Cursor CLI start the plugin's hooks for that event.
- **What the plugin changes.** It adds an entry for an event that has none, in the workspace file only. It never removes
  or edits an entry or any other key, and it leaves a file it cannot parse as it is. When it adds entries it rewrites the
  file's layout (two-space indentation, also in a file you track); keys keep their order. It does not write when the
  workspace is your home directory, whose `.cursor/hooks.json` is your own global file. It writes only for an interactive
  Cursor CLI session: not for the editor, a background agent or a declared headless run.
- **The file stays.** A session end does not remove it, so the step above is once per workspace.
- **Keep it out of your commits.** The file is setup for your own sessions. Add `.cursor/hooks.json` to your own ignore list
  (`.git/info/exclude`, or your global ignore file) so it does not show as a change, and each new checkout gets it again. If
  you keep your own hooks in that file, track it as you do any config.
- **Your own entries serve.** An entry of your own for these events in the workspace file does the same job, and the
  plugin adds an entry only for an event the workspace file lacks. The plugin does not read `~/.cursor/hooks.json`: if your
  global file has the entry, the first-session line below is printed although the hook runs.
- **The first session runs without turn-end checks.** Cursor CLI reads hook files once, when a session starts, so the
  session that gets the file runs without these hooks. Step 0 prints "Turn-end checks are off in this session: Cursor CLI
  reads its hook files at start. In an interactive Cursor CLI session they are on from the next one; a headless `agent -p`
  run never has them, so declare it headless", and the flow runs. In that session no hook can file your answer to a gate
  question, so a gate that has a default takes it, and the line says so. The flow itself closes its window and goes on to
  its next stage at each hand-off, as it does where the plugin's hooks are off (`docs/limited-mode.md`), so a chained
  `/simulate` still runs stage to stage; nothing judges the final report. If your file already had a `stop` entry and lacked
  only the prompt entry, the checks at a turn's end run, and the line says only that answers to questions are not filed in
  this session. Start a new session and the checks are on. Two
  sessions that start together can drop a hook you saved between the plugin's read and its write; that is accepted.
- **A file the plugin cannot use.** If `.cursor/hooks.json` cannot be read (it has comments, or is not valid JSON of the
  shape above) or the plugin cannot write it, Step 0 stops with `NOT READY (hook file)` and shows the lines to add under
  `"hooks"`. The plugin never rewrites a file it cannot read, so your comments stay. Cursor CLI itself loads a file with
  comments, so a flow stops there even when your own prompt entry runs: add an entry for each of `beforeSubmitPrompt` and
  `stop` that the file lacks, start a new session and run the flow again.
- **A file with no usable `version`.** Cursor CLI drops the whole file when `version` is not an integer of at least 1.
  If the file has entries and no usable `version`, the plugin leaves it as it is, and Step 0 stops with
  `NOT READY (hook file)` naming `version`. Set `"version": 1` in it: that turns on every entry the file already holds.

## Run a flow

Start `agent --approve-mcps` in your agent's project and type the flow's name with a slash:

```text
/simulation-scan-agent <path to your agent>
```

- **Start with `simulation-scan-agent`.** The skills `simulation-setup` and `simulation-setup-python` (and the other
  building blocks) are steps of the scan, which reaches them by file path.
- **Answer a gate in your next message.** Cursor CLI has no ask tool, so a flow asks its question in plain text and ends
  its turn. Answer in your next message.
- **Choose a Claude model if your plan has one, not Auto.** The skills are tuned on Claude, and Auto picks a model for
  each request. `agent models` lists what your plan offers, and `agent --approve-mcps --model <model>` starts a session
  on one. Some plans, the free plan among them, offer no Claude model. The plugin does not choose a model for you.
- **Keep gated steps in the main session.** A Cursor CLI subagent has its own session id, so the guards, which are keyed
  by session, do not follow it into one.
- **A flow waits in its turn.** Nothing wakes a session when a background command ends, so a flow polls a long job in
  short steps and keeps its turn open.
- **An MCP call ends after 60 seconds.** Cursor CLI's MCP client gives a call 60 seconds to answer, whatever the server
  sends meanwhile, and shows `MCP error -32001: Request timed out`; the backend keeps working. A backend call that
  changes something (`end_edit_session`, `interact_edit_session`, `score_run` and the other edit and score calls) is
  never sent again with the same arguments after such an error: the plugin refuses the repeat, and the flow stops with
  the unavailable message. A job start or a read may be sent again once, as on the other harnesses.

## Headless runs

`agent -p` is a declared headless run, with no turn-end check. Declare that nobody is there with
`PLURAI_SIM_NONINTERACTIVE=1` or `workspace.run_driver: headless`; the gates, the defaults and the precedence are in
[Headless runs](install-shared.md#headless-runs).

```bash
PLURAI_SIM_NONINTERACTIVE=1 agent -p --force --approve-mcps --trust "<the flow to run, in words>"
```

**`--force` runs every shell command without asking**, except what Cursor CLI's own deny list refuses. Use it only in a CI
checkout you trust. Under `-p` nobody can approve a shell command and the allowlist holds almost nothing, so without it the
flow's first command is refused and the run stops; the flow runs `bash` and `python3`.

- **No turn-end check runs.** Under `agent -p` Cursor CLI sends no prompt hook and no turn-end hook, so nothing
  judges the flow's final report. The tool guards run, a gate takes its declared default, and the skill's own Step 0
  line arms the flow. Step 0 prints that no turn-end check runs, and names the `handoff` command that stands in for the missing
  hook: a `/simulate` run goes from stage to stage by it, inside the one turn, and ends on its closing message, which says
  in one line that this was a headless run and no turn-end check ran.
- **Declare a CI run headless.** A first `agent -p` run in a fresh checkout is not refused, because the plugin cannot tell
  it from a first interactive session; it runs without turn-end checks. Declare it with `PLURAI_SIM_NONINTERACTIVE=1` so
  the run says so and takes the gates' defaults.
- **An undeclared run is refused.** A `-p` run that declares neither setting stops with a named line.
- **Name the flow in words.** Whether `-p` expands a leading `/name` is not measured here.
- **A refused shell command ends the run.** A run started without `--force` stops on its first refused command with one
  line that names the setting. The plugin refuses any edit of `~/.cursor/cli-config.json` or `.cursor/cli.json`, so the
  session cannot widen its own permissions; the person who starts the run decides them.
- **`--trust` is yours to give.** It trusts the working folder without asking, as the dialog does in the TUI. Use it only
  in a folder you trust.

## What is not the same as on Claude Code

Each difference is stated where it applies above: the flow started by name with a slash, no ask tool, the model
Cursor CLI chooses unless you pass `--model`, subagents outside the session-keyed guards, the import of a Claude Code
copy, hooks on the system `python3`, and the platforms. Three more matter in practice:

- **Approval prompts.** Without `--force`, a session asks for approval of each shell command and of each of the plugin's
  MCP calls; `--approve-mcps` does not stop `Run this MCP tool?`. One `/simulation-run` followed by `/simulation-fixes`
  asks about 60 times (about 8 for MCP tools, about 53 for shell commands). "Allowlist" removes the
  prompt for what it names, and Run Everything stops the shell-command prompts ([Approval prompts](#approval-prompts)).
- **The first session in a new workspace has no turn-end checks** unless you ran the step in
  [Before the first launch in a workspace](#before-the-first-launch-in-a-workspace-optional) first. The second session has
  them ([The workspace hook file](#the-workspace-hook-file)).
- **Speed.** In one measured end-to-end `/simulate` on the same agent, Cursor CLI on its Auto model took about
  twice as long as Claude Code. It is one measurement, not a promise. A Claude model
  (`agent models`) is the closer match to the one the skills are tuned on.

Two differences are shared by all harnesses: [A turn that dies](install-shared.md#a-turn-that-dies) (no heartbeat, no
background wake-up) and [The overview page](install-shared.md#the-overview-page) (a file, not a link).

## Privacy

The plugin sends no client-side telemetry. See [Privacy](install-shared.md#privacy).

## Known residual risks

Gated steps run in the main session; do not move a flow into a subagent.

`agent -p` cannot run a flow that needs your answer unless you declare a headless run driver; otherwise it stops with a typed finding.

`agent -p` without `--force` cannot run a flow at all: its shell allowlist refuses the flow's commands. Start the run with `--force`, in a checkout you trust.

If a flow stops with no report and no question, re-invoke the same command; it resumes.

If your organisation disables hooks or MCP servers, the flow refuses to start and names the setting.

The Cursor editor, cloud agents and self-hosted workers are not covered.

Known limitations:

- **The first session in a workspace** runs without the turn-end check, and `halt_gate` stands down in it: a stop's halt is
  not held against a job start. See [The workspace hook file](#the-workspace-hook-file) and
  [Cursor CLI's first session](limited-mode.md#cursor-clis-first-session).
- **Headless MCP approval is not measured.** Whether `agent -p` approves the plugin's MCP calls with `--force`,
  `--approve-mcps` or neither has not been measured here.
- **Another server's tool can be selected by the plugin's guards.** Cursor CLI's hook payload carries no MCP server name, so a
  tool of another MCP server that has the same verb name as one of Plurai's backend tools is matched by the plugin's guards as
  if it were Plurai's.
- **`mcp_timeout_guard` can refuse a resend that would have been safe.** Cursor CLI's MCP client gives up on a call after 60 s.
  The guard then refuses to send the same non-replayable write again, even when the first call never reached the backend.

## Update

An imported copy updates through Claude Code:

```bash
claude plugin marketplace update plurai && claude plugin update plurai-simulation
```

A native install updates by re-indexing the marketplace:

```bash
agent plugin marketplace update plurai-plugins
```

Restart the session afterwards. If the plugin page still shows the old version, install the plugin again from it.
