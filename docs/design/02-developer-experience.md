# Developer experience

The target experience: describe a job to your agent, see it pass locally, merge one PR, and then forget about it until something breaks. Below is one developer, Ana, using Claude Code.

## 1. Setup, once per repo (about two minutes)

```
$ uv tool install uvcron
$ uvcron init
✓ Created tasks/ and .env.example
✓ GitHub CLI authenticated as ana (repo: acme/ops-scripts)
✓ Added the uvcron skill to AGENTS.md for your agent
  Next: ask your agent to create a task, or run `uvcron new <name>`
```

Init runs every check that could fail later (gh login, repo, uv version) so nothing breaks mid-deploy.

## 2. Creating a task

Ana asks: *"Every weekday at 9am Lisbon time, post PRs open more than 2 days to #eng in Slack."* Guided by the skill, the agent runs `uvcron new stale_prs` and writes the script. It sees the script needs a Slack webhook and runs `uvcron secrets request stale_prs`, which opens the secure form for Ana (see 05-secrets-and-oauth.md). Then it runs `uvcron test stale_prs`, which executes the script once locally with `UVCRON_DRY_RUN=1`, so the output says "would post 3 PRs to #eng" instead of posting.

## 3. Deploying

```
Deploying stale_prs → GitHub Actions
  + .github/workflows/uvcron-stale_prs.yml
  ✓ Secrets set: SLACK_WEBHOOK_URL (value not shown)
  ! Scheduled workflows only run from the default branch.
    Opened PR #41 "Add uvcron task: stale_prs". Merge it to activate.
```

After the merge, uvcron triggers one manual run so Ana sees a green cloud run on deploy day. GitHub cron is UTC-only, so the compiler schedules both UTC hours for "9am Lisbon" and the runner skips the one that isn't 9am locally; daylight saving never reaches Ana.

## 4. Day to day

```
$ uvcron status
 Task           Backend  Schedule        Last run      Next run (approx)
 stale_prs      github   Weekdays 09:00  ✓ 2h ago      Tomorrow 09:00
 weekly_report  github   Fri 17:00       ✓ 3 days ago  Fri 17:00
 sync_crm       github   Every 30 min    ✗ 12 min ago  in 18 min
 backup_notes   local    Daily 23:00     ✓ yesterday   23:00 (fires on wake)
```

The same answer is one question away in chat ("is everything running?"), and `TASKS.md` shows it to teammates without uvcron installed. The goal is that Ana rarely looks.

## 5. When something breaks

1. `sync_crm` fails after the CRM renames a field. With `on_failure = { issue = true }`, the issue `uvcron: sync_crm is failing` opens with the run link.
2. Ana assigns it to her agent (or it is assigned to one by default); the agent reads `uvcron logs sync_crm --failed --json` and opens a 2-line fix PR.
3. Ana reviews and merges. The next run passes and closes the issue.

Without the issue, Ana asks her local agent "why is sync_crm failing?"; it runs the same `uvcron logs` command, fixes the script and tests it.

## 6. Changing, removing, and the local path

Editing a task is editing a file; `status` flags "changed locally, not deployed" until Ana redeploys. `uvcron remove` deletes the workflow and offers to delete secrets no other task uses. With `target = "local"` the same flow installs a launchd or systemd entry instead, with no PR and no secret sync.

## Friction points to design hardest

| Moment | Risk | Answer |
| --- | --- | --- |
| First deploy | Schedules only run from the default branch | Deploy opens a PR and says why |
| Entering secrets | Can't happen in chat; users stall | Secure local form (05-secrets-and-oauth.md) |
| Day one | No green run until the first schedule | Trigger one run right after merge |
