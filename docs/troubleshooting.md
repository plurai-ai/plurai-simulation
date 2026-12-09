# Troubleshooting

## Auto permission mode

The plugin's commands run under Claude Code's **auto mode** with no setup.

The overview page is published once per run, at its end, from your project's `plurai_sim/artifacts/`. Claude Code asks
before publishing a file outside the folder it was started in, in every permission mode, and an `Artifact` allow rule
does not skip that question: start `claude` from your agent's folder or any folder above it. Otherwise the plugin
publishes nothing and names the local page instead. The first publish of the project's page may still ask once.

If the classifier ever blocks a plugin script call in your environment, the durable fix is an
`autoMode.environment` or `autoMode.allow` entry in `~/.claude/settings.json` (keep the literal
`"$defaults"` entry in any list you set), for example:

```json
{
  "autoMode": {
    "allow": [
      "$defaults",
      "Running scripts under the plurai-simulation plugin directory (flow-window.sh, poll_job.sh, wait.sh) is routine simulation-flow work"
    ]
  }
}
```

## Long flows and automatic compaction

Claude Code only. While a flow runs, the plugin keeps the full conversation: it blocks Claude Code's automatic
compaction until the context is near the model's real limit. A compaction keeps only the start of each skill the flow
loaded, so a flow that compacts loses most of its instructions and has to read them again.

- The hold covers the flow and its subagents, and only while the flow runs. Outside a flow your own setting applies.
- It also applies when you or your administrator chose a smaller auto-compact window (`/autocompact`,
  `autoCompactWindow`, `--autocompact` or `CLAUDE_CODE_AUTO_COMPACT_WINDOW`).
- Cost: inside a flow a request can carry up to about 900K tokens of context. Claude Code's default window on these
  models is about 400K, and its compaction runs at about 367K.
- It holds a session only when its Claude Code model has a 1M context window by default, and not when
  `CLAUDE_CODE_DISABLE_1M_CONTEXT` is set, which gives the model a 200K window. Claude Code's model documentation lists
  those models. Other models, and gateway aliases, compact as usual. A `/compact` you type is never blocked.
- If a route enforces a smaller limit than the model (some gateways do), one request fails with "Prompt is too long".
  The plugin then stops holding for the rest of the session, so the next turn compacts and fits. A helper agent of the
  flow that overflows fails once in the same way, and the flow continues without the hold. Where the session can resume
  itself after a failed turn, it does so once; otherwise type `continue`. A headless run (`claude -p`) ends with that
  message and exit code 1. Resume the same session (`claude -p --resume <session id> "continue"`): the resumed turn
  compacts and continues.

To turn the hold off, set `PLURAI_SIM_CONTEXT_HOLD=0` in the environment that starts Claude Code.
