# Secrets and OAuth

The agent knows every secret's name and never its value; the developer enters each value once in a purpose-built form; uvcron keeps local and GitHub copies in sync, including OAuth tokens that refresh themselves.

## Principles

- **Values never enter the chat.** Agent-facing commands take and return secret names and statuses only. No command prints secret values.
- **The best secret is one you don't enter.** Before asking, uvcron checks for a credential it can reuse or avoid.
- **Enter once, use everywhere.** One local store feeds the local runner and GitHub sync.
- **Check on entry,** not at the first scheduled run.

## 1. Declare

Each task declares every secret it reads, one line per secret, and the line carries what the form needs to help the human. The declaration is the source of truth for sync and gating; `uvcron check` only warns when the code reads an env var literally (`os.environ["X"]`) that isn't declared, because a secret read through a helper can't be found by scanning ([ADR 0003](../decisions/0003-declared-secrets.md)):

```toml
[tool.uvcron.secrets]
SLACK_WEBHOOK_URL = { help = "Incoming webhook for #eng", get = "https://api.slack.com/apps", pattern = "^https://hooks.slack.com/" }
CRM_API_KEY = { help = "HubSpot private app token, read-only CRM scopes", get = "https://app.hubspot.com/private-apps" }
```

## 2. Avoid

| Need | What uvcron does instead of asking |
| --- | --- |
| GitHub API on the same repo | Uses the job's built-in `GITHUB_TOKEN` and writes the matching `permissions:` block |
| GitHub API locally | Offers `gh auth token` for local runs only |
| Value already in your shell or `.env` | Offers to import it, showing the name and a masked preview |
| Team password manager | Accepts references such as `op://Ops/Slack/webhook` and resolves them at sync time |

## 3. Enter: a secure local form

When secrets are missing, the agent runs `uvcron secrets request <task> --json`. uvcron starts a one-time page on `localhost` with a random token in the URL, opens it in the browser, and returns only `{"status": "waiting", "missing": 1, "url": "…"}`. The page shows, per secret:

- the name, the agent's help text and a "Get one" link to the provider's page;
- a masked input with live format checks against `pattern`;
- a **Test** button that makes one harmless call where the provider allows it (Slack `auth.test`, a `GET /me`).

When everything is saved, the page closes itself and `uvcron secrets status --json` returns `{"SLACK_WEBHOOK_URL": "set, tested"}`. Headless machines use `uvcron secrets set` with hidden input.

## 4. Store and sync

- **Local store:** the macOS login keychain, through the `security` CLI (built: `uvcron secrets set`, read by `uvcron run`). Not `keyring`: the keychain trusts the program that created an item, and `/usr/bin/security` never changes, while a Python binding ties items to an interpreter that `uv` replaces, which brings up an "allow access?" dialog in an unattended launchd run. A store for Linux servers waits for a non-macOS local backend.
- **Sync:** `deploy` uploads only the secrets a task reads, with `gh secret set` (built), and maps them into that job's `env` alone. It uploads the ones the repo lacks and never replaces an existing one; replacing waits for rotation.
- **Drift:** uvcron records when and a short fingerprint of what it last pushed, so `uvcron secrets status` shows whether local and GitHub copies match. GitHub never reveals values.
- **Rotation:** `uvcron secrets rotate NAME` reopens the form for one secret and re-syncs every task that uses it.
- **Redaction:** GitHub masks registered secrets in logs; the local runner applies the same masking.

## 5. OAuth2

uvcron ships provider presets: small data files with auth and token URLs, default scopes, whether refresh tokens rotate, and a setup guide link. Presets are auth metadata, not SDK wrappers.

| Credential type | Examples | How uvcron handles it |
| --- | --- | --- |
| Static token or key | Slack bot token, Notion internal integration, HubSpot private app | The form above. Presets steer the agent here first when a provider offers it. |
| Client credentials | Most machine-to-machine APIs | Store client ID and secret. The runner fetches a fresh access token before each run and passes it to the script in an environment variable. |
| User consent, stable refresh token | Google APIs for a single user | `uvcron auth google --scopes gmail.readonly` runs the browser consent flow on a localhost redirect with PKCE, stores the refresh token and syncs it. The runner exchanges it for an access token before each run. |
| Service account | Google Workspace with domain-wide delegation | Preferred over user consent for org-wide jobs; the form accepts the JSON key by drag and drop. |
| User consent, rotating refresh token | Providers that issue a new refresh token on every refresh | Later (Phase 3): the runner writes the new token back through a repo-scoped GitHub App or fine-grained token. |

The user-consent flow needs the developer's own OAuth client for most providers; the preset's guide walks through creating one, and `uvcron auth` collects its ID and secret in the same secure form.

**When OAuth breaks, a human must act, so uvcron says exactly what to do.** A refresh failing with `invalid_grant` is labelled "re-authorization needed", the notification includes the one command to run (`uvcron auth google`), and agent handlers are skipped. Google OAuth apps left in "Testing" status issue refresh tokens that expire after 7 days, so `uvcron auth` warns and links to how to publish the app or use an internal one.
