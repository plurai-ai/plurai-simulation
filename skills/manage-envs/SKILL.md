---
name: manage-envs
user-invocable: false  # internal building block of the simulation-* product commands; hidden from the / menu (still model-invocable)
description: >-
  Save, switch and list workspaces (named setups under plurai_sim/envs/); history, versions, what changed, use an older version. Natural language: "save this as env <name>", "switch to env <name>", "list envs", or with "workspace".
allowed-tools: Read, Grep, Glob, Write, Edit, Bash
---

# Manage workspaces

You are the LOCAL Claude Code agent. A **workspace** is a committable,
switchable bundle that ties the customer's local input artifacts to the exact
backend-generated env / scenarios / evals they were produced against (each named by a commit), so the
customer can version it in git, switch between several, and reproduce later.
"Env" means only the mock environment inside a workspace. The customer's older phrases "save this as env",
"switch to env" and "list envs" name the same operations; answer them in the word "workspace".
The folders and files keep their names (`plurai_sim/envs/`, `plurai.env.yaml`, `.active-env`).

```
plurai_sim/
  envs/
    billing-happy/                # local alias (the directory name)
      plurai.env.yaml             # MANIFEST: workspace_id + env/scenario/eval shas + fingerprints (committed)
      plurai.config.yaml          # aligned inputs (committed)
      simulation_prd.md
      scenario_variables.yaml
      scenario_state_schema.yaml
      eval_intent.yaml / policies_config.yaml / simulate.py ...
    refunds-edge/                 # a second coexisting workspace
      plurai.env.yaml ...
  .active-env                     # one line = active alias (gitignored, local state)
  .mock_service_url               # runtime handle written at activation (gitignored)
```

The **directory name is a local alias**; the manifest's `workspace_id` and its three commit shas
(`env_sha`, `scenario_sha`, `eval_sha`) are the canonical key. The backend keeps every commit of the env, the
scenario set and the eval set, and runs one mock per env commit at `/mock/<workspace_id>/<env_sha>/` —
switching to a workspace wakes the mock of the env commit its manifest names (it does NOT need
regeneration). Only the running mock is ephemeral. A workspace built before commits holds ids instead; the
first call after the update links them (see the first-call link below).

<!-- BEGIN backend-check: generated from ${CLAUDE_PLUGIN_ROOT}/docs/backend-check-block.md; edit there -->
## Check the backend first

Before anything else in this skill, run the backend check. It needs no backend tool and no SDK, and it comes before the
tool-list step of the error posture:

```bash
python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/backend_check.py"
```

- Exit 0: go on. A line it printed is an update notice: say it once, as printed, first; it stops nothing.
- Exit 7 is a version refusal: follow the error posture's version refusal rule. Say what the check printed, verbatim and
  alone, with nothing before it: not the exit code, not that it is a refusal. Then stop. No tool call, scan or setup follows.
- Exit 8 is a credit refusal: its line is `CREDIT-STOP: <sentence>`. Follow the error posture's credit refusal rule.
- Exit 3 prints one line. A `SETUP` line (no usable login; this skill has no readiness step, so the check is its login
  test): run the `harness-setup` skill from the command the user typed (`from /<command>`) and show the user nothing from
  the line. That skill checks the backend after its login, so go on when it reports Plurai set up, and stop when it stops.
  Any other line, such as a `NOT READY` line for hooks Codex has not trusted: tell the user in plain words what it says
  to fix, and stop.
<!-- END backend-check -->

<!-- BEGIN error-posture: generated from ${CLAUDE_PLUGIN_ROOT}/docs/error-posture.md; edit there -->
## Error posture — findings are evidence, internal issues are yours to handle

Backend errors, warnings, diagnostics and gate findings are internal: never show the customer
raw backend output. Read the raw error or finding yourself, always.

**Gate findings are evidence; you decide.** On `gate_findings`, a refusal naming a `gate_id`, or an
overrule outcome of `stale` or `refused` on `gate_authority.overrules`, follow
`${CLAUDE_PLUGIN_ROOT}/docs/gate-findings.md` (read it the first time one appears). Never ask the
user about a finding or an overrule; never put either in a report.

**Any Plurai tool error.** On an error from a Plurai tool or a `plurai` command, run
`python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/backend_check.py"` once, before anything else, adding `--close <flow>` when this
command's Step 0 armed a flow window. On exit 7, 8 or 3 it explains
the error: say what it printed as the rule for that exit code does (exit 7 the version refusal below, exit 8 the credit
refusal, exit 3 item 6), and never paraphrase the tool error. On exit 0 it does not explain the error: handle the error
with the items below.

**Version refusal.** The software is refused, not the project; nothing here is yours to fix. On exit 7 of
`python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/backend_check.py"`, or of any plugin script that reaches Plurai (`sdk_call.py`,
`poll_job.sh`, `run_wait.sh`, `mcp_call.py`), what it printed is the refusal: stop, and say those lines verbatim and alone,
nothing before them, not even `exit 7`. Their last line is the update command, or the contact hand-off: add nothing after it. Close the flow window
this command's Step 0 armed first and silently: the check run with `--close <flow>` closed it in its own call; after
any other script run the `flow-window.sh close` line of its `NOT READY` stop. Never retry; never run `harness-setup`, ask the user to log in, reconnect or give a key. A later request in this
session gets the same lines: run the check again and say what it prints. Items 1, 2, 3 and 6 below do not apply.

**Credit refusal.** Neither a fault to fix nor a provider refusal. On a line `CREDIT-STOP: <sentence>`, a `plurai`
command that exits 13 on a credit sentence, or a credit block in a tool result or job envelope
(`terminal_reason: credit`, or `code` one of `insufficient-credit`, `new-run-refused`, `free-tier-ceiling`,
`credit-unavailable`, `credit-refused`): stop, whatever the snippet's own fallback says, and say what
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/stop_message.py" refusal (--sentence "<the sentence>" | --refusal <the block's JSON>)
--continue "<the user's command>" --done "<outcome>"` prints, verbatim and alone (with `--refusal`, add
`--plurai "$PLURAI_BIN"` when you hold it). `<the user's command>` is the slash command the user typed to start this
flow (for example `/simulate`), or their request in words; never this skill's name. Exit 5 means it names a skill the
user cannot type: run again with the user's command. For `credit-unavailable` the command prints the contact hand-off with
no continue line: say it. The run stays halted until the user's next message lifts it, as for capacity.

Read `${CLAUDE_PLUGIN_ROOT}/docs/credit-refusal.md` the first time one appears, and when a tool reports a payment
refusal with no block. Say the stop once, then only what is new. When the stop has a continue line, name no other
command or skill, then or later: that line is the one way on. Never retry the refusal; never run
`harness-setup` or ask the user to log in again; never ask for a key; never name or suggest a model; never start
another job. Items 1, 2, 3 and 6 below do not apply.

**SDK install question.** When `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/resolve_plurai.py" --ask` exits 3 and its stderr holds
`resolve_plurai: REFUSED` with `header:`, `question:` and `options:` lines, the SDK here is older than this plugin release
needs, or this project's environment holds none: ask the question once, exactly as printed, through the blocker gate. That call
sanctioned it, so the ask tool is your next action, with no text before it; if the lines say to run
`bash "${CLAUDE_PLUGIN_ROOT}/scripts/flow-window.sh" sanction blocker` first, run it. On `Install it`, run the
`--install-pin` command the lines name, unchanged, tell the user its last line, then run the command that stopped again from
its start. On `Not now`, or when nobody can answer, close the window as the version refusal rule does, then say the stop
lines that follow the question, verbatim and alone, and run nothing after them. Stop lines with no
question are said the same way. Never run `harness-setup` for it, and never offer another install.

On any other backend error or warning:

1. **Fix it yourself, silently.** Retry a transient failure (retry rule below). When the error names something
   this side can change (a malformed parameter, a stale or missing local artifact, an input the skill's error table
   names, the corpus's shape), change it and re-run the call once with the changed inputs: that fixed re-run is item 1,
   not a retry. At most one fixed re-run per failed call, never a third run. Say no sentence about the fix, the re-run,
   the wait or the re-call, before or after it: the next text the user reads is the flow's normal output. A fixed re-run
   that fails on something the user must supply is item 2; on anything else, item 3.
2. **User-actionable input problem:** say what to change in product terms ("the PRD has no
   refund-policy section"), never the backend's error text, exception or internal field names.
   If the missing input blocks the flow (a provider key unset or expired, credentials, a service
   that stopped answering), ask; never degrade silently. Sanction the ask first with
   `bash "${CLAUDE_PLUGIN_ROOT}/scripts/flow-window.sh" sanction <gate>` (never a raw write to a
   flow marker), ask once, at discovery, in product language, offer this skill's fallback, and
   resume on the answer. A sanction allows one ask call, within 10 minutes: put every question the
   gate needs into it, and never ask twice. Where you cannot ask the user at all, run
   `bash "${CLAUDE_PLUGIN_ROOT}/scripts/flow-window.sh" unasked <gate>` and never ask in prose.
   Where the ask is a plain-text question (no ask tool), ask one question with its options and end
   the turn on it: the next prompt is the reply. Where `request_user_input_async` is the ask tool,
   send exactly `{"questions":[{"title":"<the question>","options":["<option>","<option>"]}]}`
   and no other key (a call with an unknown key is rejected, and the sanction survives it). Never
   call `request_user_input`. A run with nobody at the terminal declares its run driver first
   (`workspace.run_driver: headless`) so the gate takes its default; an undeclared run ends on the
   question and waits for nobody.
   With `workspace.run_driver: headless`, sanction and ask the same way: the guard replies with the
   gate's default or files a `run_driver_input_required` finding for you to report. Never guess.
3. **Unfixable from here** (a misconfigured backend, a failure nothing on this side can change, a fixed re-run that
   failed again, a missing server-side capability, a `security` finding, an overrule outcome of `refused`): when the
   remedy is a grant or credential only the user holds, ask as in item 2. Otherwise stop on the contact hand-off: say
   what `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/stop_message.py" contact --done "<outcome>"` prints (each `--done` an
   outcome that names what exists, with its id), verbatim and alone. The contact hand-off is for typed faults; a
   transport failure with no envelope ends on the unavailable stop (retry rule). A refusal typed `code: capacity_exhausted`, a job envelope whose
   `capacity` is set (any status), an `unavailable` block or a job envelope with `terminal_reason: unavailable` instead
   takes `stop_message.py refusal --refusal <its JSON>`; never quote the provider's own limit text. A typed block wins
   over the fault rule and over `terminal_reason`: a failed job with `terminal_reason: internal_error` that holds an
   `unavailable` block is the unavailable stop, never the contact hand-off.

4. **Cost figures and backend internals stay internal.** `total_cost_usd` and every backend spend
   figure stay out of everything the customer sees, the final message included. So do the
   backend's internal ports (a mock service's loopback port), process ids and filesystem paths;
   a deployed mock's only address is its public `https://<host>/mock/<workspace>/<env sha>/` URL.
5. **Internal quality-loop work is process, not product.** Defects found and fixed during
   generation or qualification stay out of the report.
6. **The endpoint is the configured backend.** The backend is the one the user logged in to with the
   `harness-setup` skill; a project `.env` file is not read. If no backend tool is in your tool list, or a
   call is refused because Plurai is not logged in or not set up, run the `harness-setup` skill from the
   command the user typed (`from /<command>`), then go on from the step you were at. Never show the
   refusal's text. Never tell the user to set, export or unset an environment variable: that is for developers
   of the plugin, never for its users. Never switch to another address to get unblocked, and never send the
   token anywhere but the configured backend.

**Before a stop, say nothing about it.** Say nothing about the error or its cause before a stop (no "credit",
"capacity", "503" or "error" wording, no apology, no status line): the stop text alone says it. Its "Done so far" lines
name what exists, with its id (for example "Scenario set saved: <name>"), never the stop or the failure.

**A stop inside a /simulate run publishes the page once.** After a stop above (the credit refusal's line, the contact
hand-off, the capacity stop or the unavailable stop), run its `stop_message.py` command and say nothing yet. Then run the
end publish, silently:
`source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh" && source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-python.sh" &&
"$PLURAI_PY" "${CLAUDE_PLUGIN_ROOT}/scripts/publish_report.py" fill "$WORKDIR" --step end --flowdir "$FLOWDIR"`. When
`publish` is true, publish the file at `report` with the Artifact tool, passing `report` as `file_path` character for
character, with `icon: "report"` and `url` set to `page` when it is not null (never `force`, never `Read` the file),
then run the same command with `done "$WORKDIR" --step end --flowdir "$FLOWDIR" --url "<the URL, or - when the publish
failed>"` in place of `fill …`. When `publish` is false, never fill again and never run `done`. Your final message, the
only one this stop has, is what the stop command printed, verbatim, then the link line `done` printed, or the `say`
lines of a fill that did not publish, if any. Say the stop nowhere else in the turn. Never run `flow-window.sh simulate
end` for the stop itself: the run is stopped, and no job starts until the user's next message. Outside a /simulate run the fill skips and adds
nothing. A typed message after a capacity or unavailable stop lifts it. A go-on continues the stage at once, without
repeating the stop text and never waiting out the time it names; a stop runs `flow-window.sh simulate end`; a question is
answered, then wait for the user.

**Retry rule — only a transient failure is retried, and only once.** Read the failed job's
`terminal_reason` first (Job envelope, beside `status` and `error`). Transient is exactly one of:
- A transport failure with no envelope (connection reset, client timeout, a reply cut in
  transit, a bare `502` / `503` / `504`). Wait first: run `bash "${CLAUDE_PLUGIN_ROOT}/scripts/wait.sh" 45 --quiet` as
  one foreground shell call, silently, and never narrate it. Then re-call a read (`job_status`, a fetch) or a `*_start`
  once, with the same arguments: the backend answers a repeated start with the first call's job or session. A refusal naming an already-open session or job from that
  call means the first call ran: continue with it. Never re-call any other call that writes (`interact_edit_session`,
  `end_edit_session`, `score_run`, `diagnose_mock`, `edit_scenario_gt`, …). A re-call that fails again, or a transport
  failure on a write that is never re-called, is the unavailable stop: say what
  `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/stop_message.py" unavailable --done "<outcome>"` prints, verbatim and alone,
  never the contact hand-off. A `poll_job.sh` that exits 69 is this transport failure: run the wait above, re-invoke it
  once, and a second 69 is the same stop.
- `terminal_reason: interrupted` from a restart (not a cancel you or the user asked for), or
  `terminal_reason: watchdog` (the backend stopped a job that made no progress).
- A failure this skill's error table marks as retried once.

Everything else is final, whatever its `terminal_reason` (`refused_inputs`,
`usage_window_exhausted`, `capacity`, `unavailable`, `credit`, `cost_cap`, `internal_error`, or none),
including a provider timeout or 5xx (`504 Provider timed out`): the backend already retries those
inside the job. Final is about re-sending the same inputs; item 1's fixed re-run, with changed inputs, is not a retry.
A retried job that fails again is final, whatever its reason. Hand it off per step 3.

**Provider refusal.** `terminal_reason: refused_inputs` is an input gate (this skill's error table
says what to fix) or the provider refusing the backend's own call. Decide by the error's shape,
never by words anywhere in `error` (a flow named `credit_limit` is not a billing problem). It is a
provider refusal only when `error` contains `SDK turn failed (HTTP 4xx)` (at its start or wrapped,
as in `corpus build failed (RuntimeError: SDK turn failed (HTTP 403): …)`) with status 400 / 401 /
403 / 404 and provider text after the marker about access, permission, the model, the
account, credit or billing. Then stop on the contact text alone, with no lead-in: say what
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/stop_message.py" contact --done "<outcome>"` prints, verbatim. No model name,
no retry, and never pass or suggest a `model`: the model is a backend decision. Provider text opening with
`AWS authentication failed · refresh your AWS credentials` is about the backend's credentials:
never repeat it and never ask the user to refresh anything.
<!-- END error-posture -->

> The drift warnings and missing-set warnings in USE / LIST below are NOT internal noise — they
> tell the user THEIR config drifted or a set THEY reference was deleted. Keep them, in plain
> product language.

## The manifest helper

All manifest reads and drift-checks go through the shipped helper — never
hand-edit `plurai.env.yaml`. The ids in it (and in the id files beside it) are written by
`${CLAUDE_PLUGIN_ROOT}/scripts/write_id_file.py` alone, from a backend answer (SAVE and USE below use its
`to-manifest` and `from-manifest` commands):

```bash
PY=python  # or the project's interpreter
EM="${CLAUDE_PLUGIN_ROOT}/skills/manage-envs/scripts/env_manifest.py"

# read (JSON)            check drift (JSON: {in_sync, drift:[{file,status,stale_downstream}]})
$PY "$EM" read plurai_sim/envs/<name>
$PY "$EM" check plurai_sim/envs/<name>
```

## The first-call link

A workspace built before commits holds the ids of its env, scenario set and eval set. The first call after the update
hands each id to the backend, which stores the artifact's last accepted state as the workspace's first commit and
returns its sha; the writer then holds the sha and drops the id. Run it before any step below that reads a
commit, in the workspace the step works in:

```bash
source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"
source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-python.sh"
"$PLURAI_PY" "${CLAUDE_PLUGIN_ROOT}/scripts/artifact_link.py" ensure --workdir "$WORKDIR" || exit $?
```

It makes no backend call when the workspace holds no id to hand over, so it is safe to run every time. Exit 3, 7 or 8
is a login, version or credit refusal: follow the error posture for that exit code. Any other non-zero exit names the
kind it could not link (an open edit session holds it): carry on with the kinds that linked, and say in one plain line
that the rest links on the next call, after the edit is finished. Never write a sha by hand: `write_id_file.py` is the
one writer, and it holds the sha in the manifest of a named workspace and in `plurai_sim/.scenario_sha`,
`.eval_sha` and `.env_sha` of the default workspace.

## The active-workspace resolver (shared rule)

Every skill that reads/writes artifacts resolves its working dir like this:

1. If `plurai_sim/envs/` exists, the **active workspace dir** is
   `plurai_sim/envs/$(cat plurai_sim/.active-env)`.
2. If `.active-env` is missing but exactly one workspace exists, use it (and write
   `.active-env`).
3. If `plurai_sim/envs/` does NOT exist, fall back to bare `plurai_sim/`
   (back-compat for single-workspace repos that predate this feature).

A commit (scenario set, eval set, env) is read with `read_id.py <scenarios|evals|env>`, never with `cat`. A named workspace
holds its commits in its manifest, the one file CI reads; the default workspace holds them in the markers of `plurai_sim/`.
In `plurai_sim/` the reader takes the folder `ci.yaml` names first, then the root marker.

### The workspace owns its 3 input artifacts

A workspace owns its **corpus**, **traces (trace brief)**, and **uploaded documents**. Direct to a
specific workspace by switching to it (the USE operation below); if none is directed the backend uses the **latest**. Each is
kept per workspace so switching workspaces switches all three:

- **Corpus** — `corpus_id` / `knowledge_bases` on the workspace manifest (already), passed explicitly to
  `generate_scenarios_start`.
- **Docs** — `doc_examples_set_id` on the workspace manifest (recorded by `/upload-doc-examples`), read
  per workspace by `/generate-scenarios`.
- **Trace brief** — the backend stores it per workspace; pass **`workspace_id=<bench workspace id>`**
  (the stdout of `source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"; python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workspace_id.py"`,
  which composes `<bench_id>.<alias>` for the active workspace) on `ground_workspace_start` (publish), on
  `generate_env_start` / `generate_scenarios_start` / `generate_evals_start` (consume), and on the
  edit/refine openers `refine_scenarios_start` / `edit_session_start` (remembered on the session, so
  its `include_trace_brief` turns stay on this workspace). Never omit it: an omitted id is the box-wide
  `default` slot any other bench can read or overwrite.

The mock env's commit travels with them: `generate_scenarios_start` takes `env_sha`, read with `read_id.py env` from the active
workspace's manifest (or marker), and the set plants only the faults that env commit injects. Switching workspaces switches the manifest,
so the call never carries another workspace's env commit.

---

## Operation: SAVE  (natural language: "save this as env `<name>`", "save this as workspace `<name>`")

Snapshot the CURRENT artifacts + backend ids into `plurai_sim/envs/<name>/`.

1. Resolve the current source dir (the active workspace dir, or bare `plurai_sim/`).
2. Create `plurai_sim/envs/<name>/` and COPY the aligned artifacts that exist:
   `plurai.config.yaml`, `simulation_prd.md`, `scenario_variables.yaml`,
   `scenario_state_schema.yaml`, `eval_intent.yaml`, `policies_config.yaml`,
   `simulate.py`, `bridge/` (never `bridge/runtime/node_modules/`), `test_mock_contract.py`,
   `verify_*.py`.
   Then copy the grounding ledger's mirror and the suite's pin beside them, in the same step and
   BEFORE the manifest is written (the manifest records the pin that sits in the workspace folder):

   ```bash
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"
   ENV_DIR="${WORKDIR%%/plurai_sim*}/plurai_sim/envs/<name>"
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/grounding_mirror.py" save --workdir "$WORKDIR" --env-dir "$ENV_DIR" \
     --workspace-id "$(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workspace_id.py" --workdir "$ENV_DIR")"
   ```

   It copies `grounding_ledger.yaml` and `.ledger_version`, byte for byte, and prints
   `GROUNDING=saved …` or `GROUNDING=ungrounded notice=…` (nothing to copy yet: saving is still fine, the inputs are
   the point, but the workspace has no pin; see below). Both files are committed with the workspace. The mirror is never edited here; see
   `${CLAUDE_PLUGIN_ROOT}/docs/grounding-mirror.md`.

   A mirror belongs to the workspace it was delivered under, and the workspace's own id is `<bench id>.<name>`: a
   pin from another workspace is refused by every generator (`other_workspace`). Saving the bare workdir's mirror
   under a new name is that case. The command then exits 3 with one line naming both workspaces and copies neither
   file; a bare workdir with no mirror yet prints `GROUNDING=ungrounded notice=…`. Either way the workspace has no pin and
   would stop at generation with `ledger_version refused (missing)`. SAVE goes on without them, and tells the user
   in one plain line (the script's wording, in product terms): the grounding pin was not saved, why (the saved
   description belongs to another workspace, or none was delivered yet), and the next step, the delivery-only repair
   below, naming no workspace id or file (the repair grounds the workspace on its description files only: traces and a corpus
   delivered under the default workspace are not carried over). Offer that repair; do not run it unasked, because it sends the workspace's description files to the backend. Never
   copy the mirror or the pin by hand.

   **Delivery-only repair** (the user said yes; no scan rerun). Deliver the workspace's own description files under the
   workspace's id, then pull and pin:

   1. Make the workspace active (`plurai_sim/.active-env` = `<name>`; the manifest is written in step 4) so `$WORKDIR`
      resolves to the workspace folder and `workspace_id.py` gives `<bench id>.<name>`.
   2. Run `/simulation-scan-agent` Step 4b items 3, 4 and 5 as written (the `ingest-descriptions` block, then
      `ground_workspace_start` with `PREVIOUS=` from `grounding_delivery.py previous` and `ADDED=` from
      `grounding_delivery.py added`, then `grounding_delivery.py record`), with `ground_workspace_start`'s
      `workspace_id` the workspace's own. A new workspace has no previous version: leave `previous` out.
   3. Wait for the job (item 6 there), run Step 4c's pull block, then
      `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/grounding_mirror.py" pin --workdir "$WORKDIR"`. It pins only a settled
      version (exit 4 when it is not): then tell the user the pin comes with the next `/simulation-generate-suite`,
      whose Step 0b waits, pulls and pins.

   The manifest records the pin itself when it exists (`pin` writes `ledger_version` into it); run step 4 first if the repair
   is run before the manifest is written. `pin` exit 3 means the manifest cannot record it: say the pin was not saved.

3. The backend handles are the current commits and dotfiles, if present: the env, scenario and eval commits
   (`read_id.py <kind>`; before the world has been stood up, i.e.
   between `/simulation-scan-agent` and `/simulation-generate-suite`, there is no env commit yet and
   the manifest records none — saving then is fine, the inputs are the point, but that workspace
   cannot be switched-to until a suite run makes its env), plus `.corpus_id`, `.doc_examples_set_id`, and — for a per-tenant
   multi-corpus setup — `.corpus_ids` and `.knowledge_bases`. The three commits travel to the new workspace on the
   backend first, under the same shas (a source that still holds ids is linked first, as the first-call link says):

   ```bash
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-python.sh"
   "$PLURAI_PY" "${CLAUDE_PLUGIN_ROOT}/scripts/artifact_link.py" copy --workdir "$WORKDIR" \
     --to-env-dir "${WORKDIR%%/plurai_sim*}/plurai_sim/envs/<name>" || exit $?
   ```

   Exit 3, 7 and 8 are refusals the error posture handles. Any other non-zero exit names the commit that was not
   copied: do not write the manifest, tell the user in one plain line that the copy did not finish and that saving
   again completes it (the copy is repeatable and changes nothing already there).
4. Write the manifest from them, with the logged-in backend's url as `backend_url`; the id-file writer reads the
   commits and dotfiles itself, records `workspace_id` and the three shas in the manifest, then writes the workspace folder's own
   markers from it, so the saved workspace holds every copy of each id that CI compares. A kind with no commit yet is
   recorded by its id. The manifest records the pinned grounding version as `ledger_version` by itself: it reads the pin
   copied in step 2.

   ```bash
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-python.sh"
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-plurai-urls.sh" || exit 1   # $SERVER_URL — the configured backend
   "$PLURAI_PY" "${CLAUDE_PLUGIN_ROOT}/scripts/write_id_file.py" to-manifest --env-dir "${WORKDIR%%/plurai_sim*}/plurai_sim/envs/<name>" \
     --name <name> --backend-url "${SERVER_URL%/}" --from-dir "$WORKDIR"
   ```
5. Set `plurai_sim/.active-env` to `<name>`.
6. Tell the user to `git add plurai_sim/envs/<name>/` (the manifest + artifacts +
   the backend-identity markers are meant to be committed; the machine-local
   handles are gitignored — see below).

## Operation: USE  (natural language: "switch to env `<name>`", "switch to workspace `<name>`")

Switch the active workspace and make sure its mock is live.

1. Resolve the workspace folder: by directory name `<name>`, OR by scanning
   `plurai_sim/envs/*/plurai.env.yaml` for a manifest whose `workspace_id` or `env_sha` matches.
   If neither matches, list available workspaces and stop.
2. **Drift check** (warn, don't block): run `env_manifest.py check`. For each
   drift entry, warn the user, e.g.:
   `⚠ plurai.config.yaml changed since this workspace was generated — its mock,
   scenarios, and evals may be stale. Regenerate them or proceed knowingly.`
3. **Link the ids a workspace holds, then wake its mock.** The workspace may still hold ids in place of commits (the first-call link
   above): run `artifact_link.py ensure --workdir "<the workspace folder>"` first. Then take the mock of the env commit
   the manifest names. The command builds its address (`/mock/<workspace_id>/<env_sha>/`, joined to the backend's
   base), writes it to the workspace folder's `.mock_service_url` (an ABSOLUTE URL, one line) and makes the health call that
   starts the mock when it is not running:

   ```bash
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-python.sh"
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-plurai-urls.sh" || exit 1   # $SERVER_URL — the whole base and its path prefix
   ENV_DIR="${WORKDIR%%/plurai_sim*}/plurai_sim/envs/<name>"
   "$PLURAI_PY" "${CLAUDE_PLUGIN_ROOT}/scripts/artifact_link.py" ensure --workdir "$ENV_DIR" || exit $?
   "$PLURAI_PY" "${CLAUDE_PLUGIN_ROOT}/scripts/artifact_link.py" mock-url --env-dir "$ENV_DIR" --workdir "$ENV_DIR" --server-url "${SERVER_URL%/}" --write --wake
   ```

   The `|| exit 1` stops a tokenless remote base from saving a URL the run cannot reach. Exit 1 with a line that the
   workspace names no env commit means no world has been stood up yet: tell the user in plain terms that
   `/simulation-generate-suite` makes one, and stop. Exit 1 after the URL was printed means the mock did not answer
   its health check: retry once after `bash "${CLAUDE_PLUGIN_ROOT}/scripts/wait.sh" 45 --quiet`, then say in plain
   terms that this workspace's mock is not available and that `/simulation-generate-suite` stands up a replacement,
   without the raw error text. Then run the seed check, accepted + read back (`/generate-mock-env` Step 6.6).
4. **Verify the commits still exist** (warn if missing): `get_artifact_history(workspace_id=<the manifest's workspace_id>, kind)`
   for `scenarios` and `evals`, and check the manifest's `scenario_sha` / `eval_sha` are listed; warn if a referenced
   commit is gone from the backend. A commit is never replaced by a newer one here: the manifest names what the
   customer's branch uses.
5. The runtime handle `.mock_service_url` was written by step 3 into the workspace folder, the active location once
   step 6 sets it. The id dotfiles come from the manifest with the id-file writer (`.corpus_id`, and `.corpus_ids` when the manifest
   carries a `corpus_ids` list; the env, scenario and eval commits stay in the manifest, which `read_id.py` reads):
   `.corpus_ids` so `/generate-scenarios` can pick up the per-tenant
   corpora — it is one of the three shapes `scripts/corpus_coordinate.py` reads, and the only one a per-tenant workspace has. The
   command is in step 6:
   it runs once the active workspace is set, so the resolver names the workspace folder.
6. Set `plurai_sim/.active-env` to the resolved alias, then write the id dotfiles of step 5:

   ```bash
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-python.sh"
   "$PLURAI_PY" "${CLAUDE_PLUGIN_ROOT}/scripts/write_id_file.py" from-manifest --env-dir "${WORKDIR%%/plurai_sim*}/plurai_sim/envs/<name>"
   ```
7. **Restore the grounding.** The workspace's mirror and pin come back with it. Run this AFTER step 6, so
   `$WORKDIR` is the workspace folder:

   ```bash
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/grounding_mirror.py" restore --env-dir "${WORKDIR%%/plurai_sim*}/plurai_sim/envs/<name>" --workdir "$WORKDIR" \
     --workspace-id "$(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workspace_id.py")"
   ```

   `GROUNDING=restored …` means the mirror is on disk and the pin is written from the workspace's marker, else
   from its manifest's `ledger_version`. `GROUNDING=other_workspace mirror_workspace=… workspace=…` means the workspace was
   saved with a mirror of another workspace: its pin would be refused by every generator, so neither came back. Warn once,
   `⚠ this workspace's grounding was saved from another workspace — it is read again from the backend`, then run the pull block
   of this skill's last step now. The workdir holds no delivery of this workspace, so the pull asks the backend for the workspace's own
   version by its id; the pin stays empty until a suite pins the version it builds on. `GROUNDING=ungrounded ungrounded, deliver first` means this workspace
   was saved without a mirror: warn once, `⚠ ungrounded, deliver first — this workspace has no grounding
   recorded; /simulation-scan-agent delivers the agent's setup`, and carry on. Switching never moves one
   workspace's pin into another: a workspace with no pin leaves the workdir with none.
   **Ledger staleness** (warn, don't block). Run this AFTER the restore above, so the pin and the mirror are
   this workspace's own. An empty runner is allowed here: the check then runs offline.

   ```bash
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"
   PLURAI_BIN="$(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/resolve_plurai.py" --ask --require 'fetch artifact')" || { [ $? -eq 3 ] && exit 1; }   # 3 = the resolver stopped or asked: follow the lines it printed, then stop. 1 = no runner: PLURAI_BIN stays empty and the check runs offline
   [ -n "$PLURAI_BIN" ] && source "${CLAUDE_PLUGIN_ROOT}/scripts/assert-backend-identity.sh" ""
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-python.sh"
   "$PLURAI_PY" "${CLAUDE_PLUGIN_ROOT}/scripts/grounding_staleness.py" --workdir "$WORKDIR" --plurai "$PLURAI_BIN"
   ```

   `STALENESS=current` or `ungrounded`: say nothing. `unverified`: nothing to compare with, say nothing.
   `STALENESS=moved` with counts: warn once, `⚠ the agent's grounding has moved since this workspace was built:
   <entries_added> facts added, <entries_changed> changed, <entries_removed> removed, <findings_added> findings
   — what moved is in artifacts/ledger_moved.yaml`; with `detail=unavailable` (offline, or the backend did not
   answer): warn that the mirror's version differs from the pinned one as of the last pull, and that what moved needs
   the backend. The pin stays; adopting the newer version is the edit path's job, never a switch's.
8. Report the active workspace, the absolute URL just written to `.mock_service_url`, and any
   drift/missing-set/grounding warnings.

## Operation: LIST  (natural language: "list envs", "list workspaces")

1. Enumerate `plurai_sim/envs/*/plurai.env.yaml`; read each manifest.
2. Annotate with backend status: `get_artifact_history(workspace_id, kind)` for `env`, `scenarios` and `evals` (is the
   manifest's commit listed?). A workspace that still holds ids is linked first with `artifact_link.py ensure --workdir
   "<the workspace folder>"` (the backend lists nothing by id), then annotated the same way.
3. Print a table: alias, env commit (first 8 characters of `env_sha`), env/scenario/eval commit present?,
   drift? (run `check` per workspace), and which one is `.active-env`.
   Read-only — does not deploy or generate anything.

## Operation: HISTORY  (natural language: "show the history of my scenarios", "what versions of the env exist", "list the commits of my evals")

List the versions (commits) one artifact of the active workspace has, newest first. Read-only; nothing is changed.

1. Pick the kind from the request: `env` (the mock environment), `scenarios` or `evals`. When the request names none,
   ask which one, once, naming all three.
2. Run the first-call link (above) in the workspace folder, then call
   `get_artifact_history(workspace_id=<the manifest's workspace_id>, kind)`. The workspace id is the stdout of
   `source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"; python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workspace_id.py"`.
3. Print one row per version: the first 8 characters of its `sha`, the kind of change (`change`: `import` is "first
   version, imported from before versions existed"; otherwise the edit that made it, in plain words), when it was made
   (`committed_at`), and its parent's first 8 characters. Mark the version the workspace uses now (`read_id.py <kind>`)
   as "in use". Two versions with the same parent are two edits made from one version: say so in one line.
4. Say that every version stays; nothing here removes one.

## Operation: DIFF  (natural language: "what changed between these two versions", "compare the evals to the earlier ones")

Show what changed between two versions of one artifact. Read-only.

1. Resolve the kind and the two versions. A version is named by a sha, by the first characters of one the history
   (HISTORY above) lists, or by "the one in use" and "the one before it". Resolve every name to the full 40-character `sha`
   from the history list; when a name matches no version or more than one, list the candidates and ask once.
2. Call `get_artifact_diff(workspace_id, kind, old_sha, new_sha)`, the older version as `old_sha`.
3. Summarise it, never the raw answer: one line per changed file (`path` and whether it was added, modified or deleted),
   then a sentence on what the change means for the customer in product terms. A binary file is listed with no patch.
   When `truncated` is true, say in one line that the answer is cut and what the `note` says was left out.
4. Show a patch only when the customer asks for it ("show me the lines", "the full diff"), for the file they name and
   in a code block. Never print every patch at once.

## Operation: USE A VERSION  (natural language: "use the older scenarios", "go back to the earlier env", "use version `<sha>`")

Make the workspace use an older version of one artifact. Nothing is removed from the history, the newer versions
stay, and there is no restore step: naming the sha is the whole change. Switching back is the same operation with the
newer sha.

1. Resolve the kind and the version as DIFF step 1 does, to a full 40-character `sha` that the history lists. A sha the
   history does not list is never written.
2. Write it with the id-file writer, in the workspace folder; it holds the sha in the manifest of a named workspace and in
   the root marker of the default one, and changes no other entry:

   ```bash
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"
   source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-python.sh"
   "$PLURAI_PY" "${CLAUDE_PLUGIN_ROOT}/scripts/write_id_file.py" set --kind <env|scenarios|evals> <sha> --workdir "$WORKDIR"
   ```

3. For `env`, switch to the mock of that version: the same `mock-url` command as USE step 3, with `--write --wake`.
   The mock is the one at `/mock/<workspace_id>/<sha>/`, so an older version needs no regeneration. For `scenarios` and
   `evals` there is no mock to switch.
4. Say which version is now in use (first 8 characters, its change and date) and that the newer versions are still
   there. When the kind is `env`, say that the scenarios and evals built on a different version of the env may no longer
   match it, and name `/simulation-generate-suite` as the way to rebuild them; never rebuild unasked.

---

## Last step — pull the grounding mirror

Run this once, after the last backend call above and before the hand-off. It copies the latest
grounding ledger version to `$WORKDIR/grounding_ledger.yaml`, so the next skill and the next commit see
it; `${CLAUDE_PLUGIN_ROOT}/docs/grounding-mirror.md` is the canonical source. It never fails the skill and
never goes in a report.

```bash
source "${CLAUDE_PLUGIN_ROOT}/scripts/resolve-workdir.sh"
PLURAI_BIN="$(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/resolve_plurai.py" --ask --require 'fetch artifact')" || { [ $? -eq 3 ] && exit 1; }   # 3 = the resolver stopped or asked: follow the lines it printed — never proceed on an empty PLURAI_BIN
source "${CLAUDE_PLUGIN_ROOT}/scripts/assert-backend-identity.sh" "" || exit 1
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/grounding_mirror.py" pull --workdir "$WORKDIR" --plurai "$PLURAI_BIN"
```

Carry on whatever `MIRROR=` line it prints: `unverified` and `ungrounded` change nothing here. No `MIRROR=`
line means the client pin or the wrong-backend guard stopped the block; run the contact hand-off (`stop_message.py contact --done`). Never write, patch or "fix" `grounding_ledger.yaml` yourself: the pull replaces it whole, and
a fact is changed in the agent's descriptions.

## gitignore

Nothing to write here. The repo root's `.gitignore` carries ONE managed block, authored by
`/simulation-scan-agent` Step 5 — that is the canonical spelling and the only `.gitignore` in
play. It commits `envs/**/plurai.env.yaml`, the aligned artifacts, and the backend-identity
markers (`.corpus_id` / `.corpus_ids`,
`.knowledge_bases`, …); it ignores the machine-local handles (`.active-env`,
`.mock_service_url`) and every extracted-content directory. A named workspace holds its commits in the
manifest; the default workspace's three commit markers (`.scenario_sha`, `.eval_sha`, `.env_sha`) are committed too. If the repo's block is
missing or its BEGIN line carries an older rev, re-run `/simulation-scan-agent` Step 5 rather
than hand-writing rules.

## Notes

- Names are local aliases (unique within a repo, since they're directory
  names). The same alias in two repos refers to two different workspaces; the
  workspace id (`<bench id>.<alias>`) is globally unique.
- Multiple workspaces coexist in one repo (e.g. one per component under test). A
  repo can also be dedicated to a single workspace — both work.
- Switching never regenerates: a health call at the env commit's address starts its mock.
  Regeneration is only needed when drift makes you WANT fresh artifacts.
