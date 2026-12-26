# Agentic Slack Bot

Multi-bot, agent-driven Slack application that answers questions about Databricks data infrastructure using OpenAI's Responses API (function calling) and a skill-routing system.

## Architecture

Four containerized services sharing a Redis queue:

| Service | Entry point | Role |
|---|---|---|
| **receiver** | `src/receiver/app.py` | FastAPI webhook — verifies Slack HMAC-SHA256, deduplicates events in Redis, enqueues to `slack_events` RQ queue |
| **worker** | `src/worker/tasks.py` | RQ consumer — loads per-bot config from Supabase, calls into `src/service/` to run the agent loop, posts reply chunks to Slack |
| **scheduler** | `src/scheduler/app.py` | asyncio polling loop — evaluates cron schedules every 180 s, enqueues `process_scheduled_question` jobs |
| **redis** | — | Message broker, event dedup store (600 s TTL), conversation history cache (24 h TTL) |

Single Docker image (`Dockerfile`) — `entrypoint.sh` selects the service via `SERVICE` env var.

## Key Flows

**User mention:**
```
Slack app_mention → receiver (HMAC verify, Redis dedup) → RQ queue
  → worker (load BotConfig from Supabase, run_agent, post reply chunks)
```

**Scheduled question:**
```
scheduler (croniter eval, Redis last-fired dedup)
  → enqueue process_scheduled_question → worker (post question + answer)
```

**PR review reminder:**
```
user asks agent to check PR approval → check_pr_approvals tool reads the thread / channel history,
  finds GitHub PR links, asks GitHub for reviewDecision, posts "<@people> waiting for review"
  as a reply in the thread of each PR still waiting (no LLM rewrites the text), and reacts
  to the Slack message of each finished PR (:white_check_mark: approved or merged, :x: closed unmerged; skipped if it already has either)
admin asks for a recurring check → schedule_pr_reminder checks once, then stores a schedules row (kind = pr_reminder)
scheduler → enqueue process_pr_reminder → worker (service/pr_reminders.py::run_reminder, no LLM)
  → reminds in PR threads; soft-deletes the row (status != active) only once its optional time limit passes
```

**Data access request:**
```
user asks agent for access → request_data_access tool checks eligibility
  → posts "Open Form" button → receiver block_actions opens Slack modal
  → receiver view_submission validates fields, enqueues process_data_access_submission
  → worker inserts a pending access_requests row (24h expiry) and posts the summary with advisory notes per request
    (principal exists or will be created, person already has a rule, requested groups missing; "could not check" when a lookup fails)
    and the findings of one model call (service/access_control/request_review.py) that reads the requests next to the existing rules (base branch)
    and the synced locations / tags, following the `access-request-review` agent skill (edit + skills sync, no deploy), to spot what is abnormal or incorrect
    and a comparison with the Linear ticket on the form (service/access_control/ticket_review.py, RFC-013): only under a Linear grant that admits the requester
    in that channel; the model answers with fixed codes, so only a link and fixed sentences are posted
reviewer replies "approve <id>" / "reject <id>" in the thread
  → service/access_control/review.py (bypasses the agent loop) resolves the principal via Databricks, stores a service principal's credentials in the secret scope when needed (see "Service principal credentials"),
    opens a PR on the data-platform repo via service/access_control/data_platform_repo.py (the rule is upserted: groups and tags are added to the rule with the same display_name / user_email / principal / filter and scope columns and values / principal_type, else a rule is appended; an email that starts with `svc-` keeps its name, no second prefix) (repo, base branch and file paths come from the
    `data-platform-repo` skill's config block, read on every use), updates status
reviewer replies "cancel <id>" (preview) then "confirm cancel <id>" in the thread (only while the PR is not merged)
  → service/access_control/cancel.py takes off the ticket's branch only what the request added (its groups and tags that the base branch or another request on the PR do not also grant; the whole rule when it is new; closes the PR when it was the last one),
    deactivates the service principal only if the bot created or reactivated it for a request that recorded that principal and no other approved request needs it (found by the recorded principal id, whatever its email: `a@x` and `svc-a@x` name one principal),
    marks the request cancelled (approve, reject and confirm cancel run under a per-ticket advisory lock plus one per name the email's principal can have)
```

**Service principal credentials** (part of the approval of a service-principal request; no tool or link shows them, [RFC-011](docs/rfc/RFC-011-service-principal-credentials-scope.md)):
```
reviewer approves a service-principal request → find or create the principal (the `service_principals` Supabase row is a pointer:
  read the principal by its Databricks id; no row or a 404 falls back to the listing; Databricks decides existence and `active`)
  → when the approval created or reactivated it, or no secret is recorded, or the recorded one expired:
    create a secret in Databricks, write the 10-field JSON under key `svc-<email>` of the Databricks secret scope
    `service-principal-credentials` (overwrites), record the secret's expiry on the row
  → a failed write leaves the request pending, no PR, and a principal this attempt created or reactivated is deactivated again;
    the requested groups are added only after the secret is stored; then the PR is opened as before
a reactivated principal has its recorded expiry cleared first, so a failed write is stored again by the retry
cancel → principal deactivated, row marked inactive, the scope key is left as it is
```

**Dataset sync** (reference data Databricks → Supabase, e.g. the data access form's locations and tags):
```
scheduler (schedules row kind = dataset_sync) → enqueue process_dataset_sync → worker
  (service/dataset_sync.py::DatasetSyncService.run_scheduled_sync) → fetch_rows from Databricks
  → fully replace synced_datasets.synced_rows (a failure or empty result keeps the old copy; failures are posted to the schedule's channel)
admin asks the agent to sync / schedule → list_synced_datasets / sync_dataset / schedule_dataset_sync tools
request_data_access → reads the synced datasets, snapshots the form's dropdown options into Redis (access_form_options:{token})
  → receiver block_actions reads that snapshot (no Supabase) to open the modal
```

**Characters** (voices bound to features and skills, see `.claude/rules/architecture.md` "Characters"):
```
worker start (entrypoint.sh) → python -m worker.seed_characters inserts the seed files (src/resources/characters/, in the image)
  whose name is missing from the characters table (insert-only; a failure never stops the worker). After that Supabase is
  the source of truth: admins ask the agent to list / add / update (fields, bindings = scope) / remove characters (the agent collects every required value, validates with dry_run, then asks for a yes before storing), or edit
  rows in Supabase. Every read re-validates a row and skips a bad one.
PR reminder (check_and_remind, run_reminder) → CharacterService.character_for_feature per thread → template voice
  (PrReminderVoice) + sender name/icon → post. Agent reply (run_agent) → character_for_skills after the router → persona
  appended to the system prompt → worker posts under the character (deletes the thinking placeholder).
One character per thread: thread_character:{channel}:{thread_ts} in Redis (14 days); a character bound to skill:core is the default voice of every task (none of the seed characters is).
```

**Channel analysis** (admins ask the agent to read a channel over a period and report insights; see `.claude/rules/architecture.md` "Channel Analysis"):
```
admin asks → check_channel_access (bot can read it? requester may see it?) → read_channel_messages pages (newest first, `before` cursor)
  → read_channel_file for a CSV / text / HTML / PDF / Excel attached to a message, only when the question needs it
  → the agent counts and writes the answer (window, messages read, whether the whole window was covered)
for counts over many messages: analyze_channel → a cheaper model (EXTRACTION_MODEL) turns chunks of messages / files into records the agent
  described, code validates, de-duplicates and counts them (per group: records, messages, dates, links) and the agent writes from the counts
scheduled: an admin schedules a self-contained question (add_schedule records them as schedules.run_as); the scheduler job runs the agent
  with no requester, only the channel_analysis tools are allowed in such a run, and they run as that admin, checked on every run
```

**Agent loop** (`src/service/agent/agent.py`):
1. Router model (gpt-6.1-sol) picks skills from `src/resources/skills/*.md`
2. System prompt = always-loaded skills + routed skills + today's date, then the persona of the thread's character (picked from the characters bound to the routed skills, else to `skill:core`)
3. OpenAI Responses API tool calls (reasoning on, `AgentConfigs.REASONING_EFFORT`) → execute_query / get_job_run_details / schedule CRUD / check_pr_approvals / schedule_pr_reminder / request_data_access / list_synced_datasets / sync_dataset / schedule_dataset_sync / list_characters / add_character / update_character / remove_character / get_thinking_animation / update_thinking_animation / list_mcp_connections / linear__* (only with a grant, see `service/mcp/tools.py`) / check_channel_access / read_channel_messages / read_channel_file / analyze_channel (tool schemas defined in `AgentConfigs.TOOLS`, `src/shared/configs.py`)
4. Up to 10 iterations; history trimmed to last 20 pairs in Redis. After a channel or file was read in a run, only the read-only tools (`domain.agent.tools.ToolPolicy.READ_ONLY_TOOLS`) are offered or run in the rest of it

## Quick Commands

```bash
make install          # uv sync --all-groups + pre-commit install
make lint             # ruff + flake8
make lint-sql         # sqlfluff against the migrations
make test             # pytest (tests/ mirrors src/)
make test-incremental # Pants: tests affected since origin/master, with coverage (CHANGED_SINCE=<ref>; CHANGED_SINCE= runs all) (RFC-014)
make pants-lock       # after a dependency change: re-export uv.lock, regenerate 3rdparty/python/default.lock (CI checks it)
make build-image      # docker buildx build
make compose-up       # docker compose up -d --build
make compose-down     # docker compose down --remove-orphans
make compose-down-clean  # + remove volumes

make db-migrate       # apply pending Flyway migrations in src/infra/db/migrations/ (reads SUPABASE_DB_URL)
make db-migrate-info  # show applied/pending migration status
make skills-sync      # replace the Supabase agent_skills table with src/resources/skills/ (reads SUPABASE_DB_URL)
make bot-list / skill-list   # bots with their skills / the skills in agent_skills
make bot-skill-add BOT_ID=<bot id> BOT_SKILLS=a,b   # let a bot use more skills
make mcp-secret-push MCP_NAME=<name>   # add a Linear credential (hidden prompt); also mcp-secret-update / -delete / -list (RFC-012)
make mcp-grant MCP_NAME=<name> MCP_BOT=<bot id>   # let a bot read with it (MCP_WRITE=1 also create/edit; MCP_CHANNELS=C1,C2 for anyone there, else its admins); also mcp-revoke

docker compose logs -f receiver   # tail service logs
docker compose logs -f worker
docker compose logs -f scheduler

WORKER_COUNT=5 docker compose up -d  # scale workers
```

`make help` lists every target, including image publishing (`make docker-build-push`).

## Deployment

Remote deployment is not in this repo. Pushing a tag matching `agentic-slack-bot-vYYYY.MM.DD.<sha>` runs `.github/workflows/image-deploy.yaml`, which builds and pushes the image to Docker Hub. The image is then rolled out by the `slack_bot_deploy` role in the separate `ansible-infra` repo (`make check` / `make deploy ENV=staging IMAGE_TAG=<tag>`; also restart and stop playbooks). That repo owns the production compose file (a copy of `docker-compose.yml` with the pre-built image) and the `.env` handling — keep it in sync when `docker-compose.yml` or required env vars change. Agent skills do not need an image: the loader reads them from the Supabase `agent_skills` table, which the next section keeps in step with the files.

Image tags are created with the *Create Tag* workflow (`.github/workflows/create-tag.yaml`, run from `master`; pick the `type`, currently only `agentic-slack-bot`). A tag is `<type>-vYYYY.MM.DD.<sha>`, so a second tag of the same type for the same commit on the same day can't be created — to retry a failed run, use "Re-run jobs" on it instead.

DB migrations run automatically from `.github/workflows/db-migrate.yaml` (Flyway via `make db-migrate`) on every push to `master`. A `dorny/paths-filter` job checks whether the push touched `src/infra/db/migrations/**`; if so, `migrate-dev` migrates the `development` database and then `migrate-staging` migrates `staging` (it needs `migrate-dev` to succeed). Each job reads the `SUPABASE_DB_URL` secret of the GitHub Environment of the same name. Flyway applies only the pending versions, so re-running is safe.

The same workflow syncs agent skills: a second path filter watches `src/resources/skills/**`, and when either filter matches, the same two jobs run `make skills-sync` (via `.github/actions/skills-sync`) *after* Flyway, replacing that environment's `agent_skills` table with the files. Running services pick the change up on their next request — no image tag or redeploy. The push that adds V13 runs the sync too, so the table is filled before the image that reads it is rolled out; if a sync fails, re-run the job or run `make skills-sync` by hand (until the table is filled every request fails).

## Environment Variables

See `.env.example`. Required:
- `SUPABASE_DB_URL` — PostgreSQL connection (bots, schedules, access_request_categories, access_requests, service_principals, synced_datasets tables)
- `OPENAI_API_KEY`
- `DATABRICKS_HOST` — workspace URL
- `DATABRICKS_WAREHOUSE_ID`
- `DATABRICKS_ACCESS_TOKEN`
- `GIT_REPO_PAT_DATA_PLATFORM` — GitHub PAT for opening access-control PRs on the data-platform repo (named in the `data-platform-repo` skill, owner `100xteam-ai`) (or `GITHUB_APP_ID` + `GITHUB_APP_PRIVATE_KEY` [+ `GITHUB_APP_INSTALLATION_ID`] for GitHub App auth, which takes precedence)
- `NGROK_AUTHTOKEN` — local dev only

Optional: `WORKER_COUNT` (default 2), `ROUTER_MODEL` (default gpt-6.1-sol), `EXTRACTION_MODEL` (the model `analyze_channel` extracts records with; default `ROUTER_MODEL`), `REVIEW_MODEL` (the model that reviews each data access request against the existing rules; default `ROUTER_MODEL`), `SCHEDULER_INTERVAL` (default 180 s)

## Data Models

**Supabase `bots` table** — bot registry (no per-bot env vars):
- `id`, `bot_token_secret_id uuid`, `signing_secret_secret_id uuid`, `active`
- The skills, admins and Slack app of a bot are keys of `settings` (V21, [RFC-009](docs/rfc/RFC-009-bot-settings-consolidation.md)): `skills` (a list of skill names: the routed skills the router may pick for this bot; the always-loaded skills load for every bot, so listing them changes nothing; a missing or empty list means no routed skill, and V21 gave every bot every skill that existed, so a skill synced later reaches a bot only when an operator adds its name), `admin_users` (a list of Slack user IDs; missing means no admin) and `app_id` (the Slack app that reaches the bot, unique among active bots; missing means no Slack event reaches it). They have check constraints for their shapes, and an unreadable stored value is read as empty / absent and logged. Nothing the agent does can change them: change them in the database (for skills, `make bot-skill-add`), merging into the document (`settings || '{...}'` or `jsonb_set`), because replacing it whole erases them
- The old columns `enabled_skills`, `admin_users` and `app_id` no longer exist: V21 copied them into `settings` and left them as generated columns for the previous image, and V22 dropped them
- `settings jsonb` (V19, [RFC-008](docs/rfc/RFC-008-bot-settings-json-column.md)): the per-feature settings of the bot, one object per feature (`thinking`); the single values above sit beside them; a key that is absent means the default (`'{}'` is a bot nobody configured; defaults live in `BotsConfigs`). Today only `thinking`: `{"thinking": {"emoji": ":eyes:", "enabled": false}}` — `emoji` is the Slack emoji of the placeholder the bot posts while it works (default `:pepe-pray:`), `enabled: false` leaves it a single static emoji instead of the growing animation. An admin changes it by asking the agent (`update_thinking_animation`), which merges only the given keys in one `UPDATE`. Check constraints keep `settings` an object and `thinking.emoji` a shortcode of at most 40 characters; a value the code can't use is read as its default and logged. A new setting is a new key (and, if wanted, a constraint), not a new column
- The V18 columns `thinking_emoji` and `thinking_enabled` no longer exist: V19 copied them into `settings` and V20 dropped them, with the trigger `bots_sync_thinking_columns` that had kept them in step
- The token and signing secret are stored in Supabase Vault; `infra/db/bots.py` resolves them by joining `vault.decrypted_secrets`. Admins rotate them with `vault.update_secret()` — no redeploy. The plaintext `bot_token` / `signing_secret` columns from V1 were dropped in V8.

**Supabase `schedules` table** — cron jobs:
- `id uuid`, `bot_id`, `cron`, `channel`, `question`
- `timezone` (IANA name the `cron` is read in; default `UTC`, a PR reminder is created in `Asia/Ho_Chi_Minh` unless the request names another), `kind` (`question` runs the agent; `pr_reminder` runs the PR reminder job; `dataset_sync` runs a dataset sync, `config.dataset` names it and `channel` is where failures are reported — `question` then holds a generated label), `status` (`active` / `completed` / `expired`; the scheduler only loads `active`, a finished reminder keeps its row), `config jsonb` (a reminder's scope, mentions, lookback, origin thread and saved progress — see `shared/configs.py`), `run_as` (the Slack user whose access a `question` schedule's channel analysis runs with: the admin who created or last edited it; null for schedules that predate V16, which may not read channels)

**Supabase `access_request_categories` table** — gates the `request_data_access` tool per bot/channel/request_type:
- `id uuid`, `bot_id`, `request_type`, `channel_ids text[]`, `reviewers text[]` (Slack user IDs allowed to approve/reject; rows of the retired `service_principal_secret` type are unused)

**Supabase `access_requests` table** — submitted requests + review state:
- `id uuid`, `bot_id`, `request_type`, `channel`, `thread_ts`, `requester_id`, `reviewers text[]`, `status` (`pending`/`approved`/`rejected`/`cancelled`), `ticket_id` (a Linear id, normalised to `KEY-123`), `repo_settings` (V24: the data-platform repository settings the approval used, backfilled for older approved rows; a cancel refuses when the skill names others now or none is recorded), `service_principal_provisioned` (V23: the approval is about to create or reactivate the principal, set before the change; false for older rows, which a cancel never touches), `cancelled_by`, `cancelled_at`, `user_email`, `principal_type`, `display_name`, `principal`, `filter_column`, `allowed_value`, `scope_column`, `scope_value`, `groups text[]`, `tags text[]`, `service_principal_id`, `pr_url`, `expires_at` (24h from creation)

**Supabase `service_principals` table** (V25) — a pointer to the workspace's service principals, shared across all bots; it holds **no credential**, encrypted or not (the secret lives only in the Databricks secret scope `service-principal-credentials`, key = the principal's display name `svc-<email>`):
- `email` (PK), `display_name`, `client_id` (applicationId), `databricks_id` (SCIM id), `active`, `credentials_expire_time` (when the secret last stored in the scope expires; null = none stored, so the next approval stores one; cleared when `databricks_id` changes), `created_at`, `updated_at`. Databricks stays the authority on existence and `active`; a missing, unreadable or stale row only costs a listing. The old `service_principal_secrets` table (encrypted secrets) was dropped by V26

**Supabase `agent_skills` table** — the skill files copied into the database by `make skills-sync` (`name` PK, `filename`, `always`, `description`, `body`); workspace-wide, replaced whole on each sync.

**Supabase `mcp_connections` table** (V27, [RFC-012](docs/rfc/RFC-012-linear-mcp-access.md)) — named Linear credentials, written only by the `make mcp-secret-*` commands; the worker reads them for the granted Linear tools:
- `name` (unique), `server`, `auth_type` (`api_key` / `client_credentials`), `secret_id` (Vault; the value is never in the table), `client_id`, `scopes`, `status`, `external_workspace_id`, `external_workspace_name`, `token_secret_id` / `token_expires_at` (V28: the cached app token, in Vault)

**Supabase `mcp_grants` and `mcp_audit_log` tables** (V28) — which bot may use a connection and who (`audience` `admins` / `channels`, `channel_ids`) and whether it may write (V31 `can_write`, default false; V31 also adds `mcp_audit_log.target`), written only by `make mcp-grant` / `mcp-revoke` (V30 dropped `mcp_connections.owner_bot_id`); one audit row per Linear tool call, and per ticket read by the access-request review (without arguments or results; V32 indexes them by bot, channel and thread) and per grant or revoke (written by the same statement as the change, as `operator`; `detail` says what changed). V29 adds `mcp_connections.secret_version`, so a token obtained with a replaced secret is never cached

**Supabase `synced_datasets` table** — reference data copied from Databricks, shared across all bots (see `.claude/rules/architecture.md` "Synced Datasets"):
- `dataset text` (PK), `description`, `source_sql` (read-only Databricks query), `enabled`, `column_names text[]`, `synced_rows jsonb` (last good snapshot, replaced whole), `row_count`, `last_synced_at`, `last_status` (`ok` / `error`), `last_error`
- Seeded by V11 with `store_locations` and `row_filter_tags`; both must be synced once after the first deploy or the data access form refuses to open.

**Supabase `characters` table** — voices the bot speaks in, shared across all bots (see `.claude/rules/architecture.md` "Characters"):
- `name text` (PK, slug), `display_name` (Slack sender name), `enabled`, `bindings text[]` (`feature:<name>` / `skill:<name>`), `icon_emoji`, `icon_url` (nullable), `persona` (appended to the system prompt of an agent reply), `voices jsonb` (one block per feature, e.g. `{"pr_reminder": {"headers": [...]}}`)
- Filled from the seed files when a worker starts (insert-only, `worker/seed_characters.py`); after that added, changed and removed through the agent's character tools or in Supabase. Every read re-validates a row, so an invalid one is skipped, not fatal; check constraints (V15) keep `voices` a JSON object and `bindings` a flat array without nulls.

Bot is resolved at runtime: receiver uses `api_app_id` → `get_by_app_id()`; worker uses stored `bot_id` → `get_by_id()`.

## Skill System

Skills live in `src/resources/skills/NN_name.md` with YAML frontmatter:

```yaml
---
name: metadata
always: false
description: Use when the user asks about catalogs, schemas, tables, or column definitions.
---
```

- `always: true` → included in every request (core, filters, formatting)
- `always: false` → router model picks based on description + conversation context
- The per-bot `settings.skills` list gates which routed skills the router may pick (empty or missing = none; the `always: true` skills load for every bot). A newly synced skill is in no bot's list until an operator adds it (see `/add-skill`)
- Git holds the files; the loader (`service/skills/loader.py`) reads only the Supabase `agent_skills` table, on every request — there is no fallback to the files in the image, and an empty table fails the request. Run `make skills-sync` to publish an edit (CI does it on merge to `master`).

See `.claude/rules/skills.md` for authoring guidelines.

## File Map

Layer-first (see [layered-architecture.md](.claude/rules/layered-architecture.md), enforced by `make lint-imports`): `api → service → infra`, with a pure `domain` every layer may import and `shared` under all of them. A feature is a name inside each layer, not a folder. Do not add a top-level folder per feature.

```
src/
  receiver/
    app.py                   # Webhook + interactivity handler (block_actions, view_submission)
    wiring.py                # Composition root: the bot repository and the cached lookup over it
    bot_cache.py             # CachedBotLookup: remembers a found bot for a few minutes (the click-to-views.open budget is about 3 s)
  worker/
    tasks.py                 # RQ task definitions (mentions, schedules, access request submission) — thin shell over service/
    wiring.py                # Composition root: builds the adapters + use cases, the `ToolServices` and the `ToolDispatcher` the agent loop runs its tools through
    seed_characters.py       # `python -m worker.seed_characters`, run at worker start (entrypoint.sh)
    bot_admin.py             # `python -m worker.bot_admin`, run by `make bot-list` / `skill-list` / `bot-skill-add`
    cli.py                   # What the operator commands share (naming the database)
    mcp_secrets.py           # `python -m worker.mcp_secrets`, run by `make mcp-secret-*` / `mcp-grant` / `mcp-revoke`: add / re-key / delete / list MCP credentials, grant / revoke them
  scheduler/
    app.py                   # Cron polling loop
    wiring.py                # Composition root: the schedule repository

  api/                       # Entry points of the agent's tools: parse the arguments, call one service, format the reply
    dispatch.py              # Per-call routing + the admin / channel category gates; `ToolServices` (the use cases the handlers run on) and `ToolDispatcher` (the agent loop's `ToolRunner`)
    access_control.py        # request_data_access handler
    access_request_view.py   # Slack modal view of the data access form + submission validation (pure, no I/O — the receiver imports it)
    pr_reminders.py          # check_pr_approvals / schedule_pr_reminder handlers (argument parsing, the replies)
    schedules.py             # list/add/update/remove_schedule handlers
    dataset_sync.py          # list_synced_datasets / sync_dataset / schedule_dataset_sync handlers
    characters.py            # list_characters / add_character / update_character / remove_character handlers
    channel_analysis.py      # check_channel_access / read_channel_messages / read_channel_file / analyze_channel handlers (format the pages and the analysis the agent reads)
    bots.py                  # get_thinking_animation / update_thinking_animation handlers
    mcp.py                   # list_mcp_connections handler

  service/                   # Use cases: orchestration, permission checks, the unit of work
    agent/agent.py           # Agent loop (OpenAI Responses API) + summarize_answer; returns an AgentReply (text + the character it spoke as)
    databricks_tools.py      # execute_query / get_job_run_details
    skills/                  # loader.py (Supabase) / router.py / sync.py (`make skills-sync`)
    access_control/          # request_form.py (eligibility, form options snapshot, the button), submission.py (persist a submitted form + post it for review with advisory notes), request_review.py (the model's review of a submission's requests, guided by the `access-request-review` skill), ticket_review.py (the comparison with the request's Linear ticket), review.py (deterministic approve/reject/cancel routing, no LLM), cancel.py (preview and confirm a cancel), verified.py, principals.py + service_principals.py (Databricks lookups, find-or-create, the Supabase pointer), service_principal_credentials.py (create a secret and write it to the scope), data_platform_repo.py (branch/commit/PR workflow on top of infra/clients/github.py; `repo_settings()` reads the repo, base branch and paths from the `data-platform-repo` skill)
    pr_reminders.py          # Collect links, check GitHub, post reminders, schedule a reminder, run one reminder tick
    dataset_sync.py          # DatasetSyncService: sync with empty/shrink guards, scheduled run, scheduling, listing
    characters.py            # CharacterService: pick for a feature or skills, list, add, update, remove, seed
    channel_analysis/        # service.py (ChannelAnalysisService: check_access, read with window / filter / paging, read_file, analyze), extraction_run.py (runs the extraction model over the chunks in parallel and counts the outcomes; knows nothing of Slack)
    bots/                    # skills.py (the operator's bot / skill lists and adding skills), settings.py (BotSettingsService: get / update the thinking animation), thinking.py (ThinkingService: posts the placeholder and animates it behind the `ThinkingMessages` port, with the per-process update throttle)
    mcp/                     # connections.py: check a Linear credential, then store, replace or delete it; grants.py: which bots may use it (operator commands); tools.py: offer and run the granted Linear tools

  domain/                    # Pure: models, errors, ports (Protocols), rules, each feature's configs class. No I/O, no SDK
    agent/                   # tools.py (the tool schemas offered, `ToolPolicy`, `UnattendedRun`), ports.py (`ToolRunner`)
    skills/                  # models.py (AgentSkill), source.py (skill file parsing; the files are in resources/skills/)
    access_control/          # configs.py (AccessControlConfigs: form limits, repo paths, PR template, patterns, wording), access_request_options.py (FormOptions from the synced datasets; Redis key of the snapshot), access_request_button.py (the button's `value` and blocks), access_request_submission.py (VerifiedAccessRequest), access_control_rules.py (renders rules_v2.yaml / service_principals.yaml entries, reads them), rule_edits.py (upsert a request's groups and tags into its rule and take them off again, as text edits), rules_yaml.py (the one safe reader of a rules text), repo_settings.py (`DataPlatformRepo`: parses the skill's `config` block), access_request_pr.py (fills the data-platform PR template), cancel_plan.py (what a cancel does, pure), ticket_review.py (the ticket comparison's model input, codes and lines, pure), request_review.py (the review model's input from the facts and the bounds on its answer, pure; what to look for is the skill), emails.py, ticket_ids.py, errors.py
    pr_reminders/            # configs.py (PrRemindersConfigs: patterns, GraphQL fields, pacing, wording), pr_links.py, queries.py (GitHub GraphQL query + parser), status.py (reviewDecision -> bucket), message.py (picks and fills in the reminder templates; the only live mentions are the validated user IDs it is given), limits.py (cron interval, expiry, timezone, mention parsing, ReminderRequestError), models.py (ScheduleRequest)
    bots/                    # BotConfig (with its `BotSettings`), BotSettingsChange / ThinkingChange, BotRepository port, errors, configs.py (BotsConfigs), thinking.py (emoji shortcode rule)
    mcp/                     # McpConfigs, models, errors, policy.py (who a grant admits); a server's own constants and rules in its folder (`linear/`: LinearConfigs, which tools write)
    schedules/               # Schedule / AddedReminder / AddedDatasetSync models, ScheduleRepository port, rules
    dataset_sync/            # configs.py (DatasetSyncConfigs: row cap, minimum interval, shrink guard), models, errors, ports (DatasetRepository, DatasetReader, DatasetFetcher, FailureNotifier)
    characters/              # configs.py (CharactersConfigs), Character / CharacterChanges (`apply_to` holds the update's merge rules) / CharacterOverview / RemovedCharacter / SeedResult, ports (CharacterRepository, CharacterSource, KnownSkills, ThreadCharacterStore), validation (pure; run on every read), persona (the fixed `## Voice` block)
    channel_analysis/        # models, configs (`ChannelAnalysisConfigs`: every constant of the feature, among them `ACCESS_MESSAGES`), errors, ports (ChannelHistory, ChannelFiles, ExtractionModel), extraction (the pure side of analyze_channel: spec checks, chunk packing, the prompt, record checks, counting), reference (channel ID / link / name parsing), file_pages (page cutting), read_scope

  infra/                     # Everything that leaves the process, by technology
    db/                      # Supabase (Postgres, psycopg): migrations/ (Flyway SQL, applied via `make db-migrate`), connection.py, bots.py (registry; token + signing secret from Vault), schedules.py (CRUD, atomic reminder / dataset-sync inserts), datasets.py (registry + snapshots; get_rows is what other features read), characters.py, known_skills.py, agent_skills.py, access_requests.py, access_request_categories.py, service_principals.py, mcp_connections.py (secrets in Vault), mcp_grants.py (grants and audit)
    clients/                 # Generic clients: linear.py (which workspace a credential opens, app tokens), mcp_client.py (list / call tools over MCP), slack.py (Web API: messages, history / replies / channel info / members / files reads, size-capped file download, modal views, mrkdwn chunking), github.py (REST primitives for 100xteam-ai/vireox-data-platform + a GraphQL call), openai_client.py (shared client + Chat Completions / Responses wrappers), databricks/ (client, sql: SELECT-only Statement API with run_query capped and Slack-formatted and fetch_rows for dataset sync, jobs, scim, service_principal_secrets: create a secret, secrets: write to a scope)
                             # ... and the adapters built on them: access_control_lookups.py (read-only lookups behind the advisory notes, incl. the synced rows), openai_access_review.py (the review model call), slack_thinking.py, slack_notifier.py, slack_history.py (Slack errors -> ChannelAccessError), slack_files.py, message_text.py (blocks / attachments / rich text -> text), openai_extraction.py, databricks_fetcher.py
    cache/                   # redis_client.py (shared Redis client), chat_history.py (per-thread conversation history), redis_thread_characters.py
    files/                   # file_kinds.py, file_parser.py + file_text.py + html_text.py (CSV / text / HTML / PDF / Excel; PDF, Excel and HTML are parsed in a limited child process), character_file_format.py + character_files_source.py (the seed files)

  shared/
    configs.py               # Env-backed config classes (Configs, GithubConfigs, AgentConfigs incl. tool schemas) + ReminderConfig (the `schedules.config` of a PR reminder) + ReminderMessages (the parts of a PR reminder's wording no character changes; the default wording is `DEFAULT_VOICE` in `domain/pr_reminders/message.py`)
    cron.py                  # Cron validation (malformed / too frequent) shared by recurring jobs

  resources/                 # Data shipped in the image, not code
    skills/                  # The agent (runtime) skill files (01–17) — NOT Claude Code skills; `make skills-sync` copies them to Supabase
    characters/              # Character seed files, inserted into the table by worker.seed_characters when a worker starts
pants.toml, */BUILD          # Pants (tests only): imports are inferred; declare a data file or `-m` module in the BUILD file
3rdparty/python/             # Versions exported from uv.lock, and the Pants lockfile
tests/                       # Mirrors src/: tests/{api,service,domain,infra,shared}/…; fakes shared across layers in tests/support/
docs/                        # prd/ and rfc/ design documents, indexed in docs/README.md (rules: .claude/rules/planning-docs.md)
.claude/
  rules/                     # Project rules (see below)
  commands/                  # /add-skill, /new-bot
  skills/                    # Claude Code dev skills (hub-managed): code-review, layered-architecture, python-code-style, python-docstrings, python-unit-tests, writing-prd-and-rfc
  settings.example.json      # Template for the git-ignored .claude/settings.local.json
```

## Rules

Detailed guidelines in `.claude/rules/`:
- [architecture.md](.claude/rules/architecture.md) — service boundaries and invariants
- [layered-architecture.md](.claude/rules/layered-architecture.md) — **where new code goes**: the layer-first layout (`api/` → `service/` → `infra/`, a pure `domain/`, `shared/`), ports only where a fake needs one, the composition roots, the dependency rule (`make lint-imports` enforces it), and one configs class per module (`<Feature>Configs` in `domain/<feature>/configs.py`; `shared/configs.py` only for what is shared). Applies to all code
- [code-style.md](.claude/rules/code-style.md) — Python style, linting, dependencies
- [skills.md](.claude/rules/skills.md) — agent skill file authoring (`src/resources/skills/`)
- [database.md](.claude/rules/database.md) — Supabase access: row dataclasses, where DB modules live, queries, migrations, tests
- [planning-docs.md](.claude/rules/planning-docs.md) — **before building**: a PRD first, then an RFC that satisfies it, for every new feature, tool, flow or table. Where they live (`docs/prd/`, `docs/rfc/`), numbering, lifecycle, and what an RFC for this repo must cover. The index of existing documents is [docs/README.md](docs/README.md)

## Development Skills

Two unrelated things are called "skills" here:
- **Agent skills** — `src/resources/skills/*.md`, loaded into the Slack bot's system prompt at runtime.
- **Claude Code skills** — `.claude/skills/`, used by you while developing. Invoke `python-code-style` / `python-unit-tests` / `python-docstrings` when writing Python, invoke `layered-architecture` (with [layered-architecture.md](.claude/rules/layered-architecture.md), which takes precedence) before deciding where new code or a new module goes, invoke `writing-prd-and-rfc` (with [planning-docs.md](.claude/rules/planning-docs.md), which takes precedence) before starting a new feature, tool, flow or table, to write the PRD and then the RFC, and run `/code-review` on your changes before opening a PR. Details and precedence over the skills' defaults: [code-style.md](.claude/rules/code-style.md).

## Custom Commands

- `/add-skill` — scaffold a new skill file
- `/new-bot` — SQL template + checklist for registering a new bot
