# Workspaces

Once you've set up a mock env + scenarios + evals, you can snapshot the whole
thing as a **named, committable workspace** and switch between several (e.g.
one per component under test). The word "env" means only the mock environment inside a workspace.

These are **natural-language operations, not slash commands** — just tell Claude
what you want and it drives the workspace manager for you:

| Say to Claude | What happens |
| --- | --- |
| _"save this as workspace `billing-happy`"_ (or _"save this as env `billing-happy`"_) | save the current setup into `plurai_sim/envs/billing-happy/` |
| _"save this as workspace `refunds-edge`"_ | a second workspace |
| _"switch to workspace `billing-happy`"_ (or _"switch to env `billing-happy`"_) | switch to that workspace and re-activate its mock, with no regeneration |
| _"list workspaces"_ (or _"list envs"_) | see all workspaces + backend status (deployed? sets present? drifted?) |
| _"show the history of my scenarios"_ (or evals, or the env) | list every saved version of that artifact, with what kind of change made it and when |
| _"what changed between these two versions"_ | a short summary of the files that differ; ask for the lines of one file to see its patch |
| _"use the older scenarios"_ (or _"go back to the earlier env"_) | the workspace names that older version; for the env, its mock is switched to match. No version is removed, and naming the newer one switches back |

Each workspace holds its inputs (`plurai.config.yaml`, `simulation_prd.md` and others) and a `plurai.env.yaml` manifest
that records what it uses on the backend. Switching re-activates its mock without regenerating it, and warns (but doesn't
block) if an input changed since the workspace was generated.

The workspace folders keep the names `plurai_sim/envs/<name>/`, `plurai.env.yaml` and `.active-env`. In
`plurai.config.yaml`, the `workspace:` key is your agent's name, not a saved workspace. Your agent's own folder, the one
that holds `plurai_sim/`, is called the project folder.

**Commit** `plurai_sim/envs/**/plurai.env.yaml`, the generated artifacts and the inputs you wrote. The plugin adds a block
to your repository's `.gitignore` that keeps machine-local files and your extracted data out of git.
