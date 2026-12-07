# Repository layout

The developer never plans a layout: uvcron proposes a place for each task and shows every task in one view. Many tasks share one repo; a repo per task is never required. That works because each task declares its own dependencies in its PEP 723 header, so two tasks can pin different versions of the same library side by side.

| Situation | Where the task goes | What the developer sees |
| --- | --- | --- |
| First task, no repo yet | A new private **home repo**, e.g. `ana/automations` | One prompt in `init`: "Create a private repo for your tasks?" The answer is saved in user config. |
| Task about a codebase ("nightly orders vs invoices check") | `tasks/` in that project repo | Deploy opens a PR reviewed with the code it checks |
| Personal task asked from a work repo ("remind me Fridays") | The home repo | The agent says where in one line; the developer can override |

**Placement rule.** The skill teaches the agent one test: if a task neither uses this repo's code or data nor belongs to the team that owns it, it goes to the home repo.

**Inside a shared repo:**

- Each job receives only the secrets it reads; per-task GitHub Environments are an option for stricter isolation.
- `status` shows monthly Actions minutes per task, so a runaway every-5-minutes job is visible early.

The home repo and the placement rule ship in the MVP because they shape the first run.

## Later (Phase 3)

- `uvcron move <task> --to <repo>`: moves file, workflow and secrets; cheap because values live in the local keychain.
- `uvcron status --all`: every repo where `init` ran, grouped by repo, from any folder.
- Team ownership: a per-task `owner`, owner-only failure notices, `status --mine`, CODEOWNERS entries, and organization secrets for values several repos share.
