# Skill Authoring Rules

These rules cover the **agent** skills in `src/resources/skills/` only. The Claude Code dev skills in `.claude/skills/` are hub-managed and follow their own format.

## File Naming

Skills live in `src/resources/skills/` and are named `NN_name.md` where `NN` is a zero-padded two-digit sequence number. The number controls load order. Pick the next available number.

Current skills:
- `01_core.md` — identity, scope, query rules (always-loaded)
- `02_filters.md` — catalog/time scope (always-loaded)
- `03_metadata.md` — information_schema
- `04_jobs.md` — Lakeflow job configs & run history
- `05_lineage.md` — table lineage
- `06_billing.md` — DBU billing & query history
- `07_access.md` — data access control
- `08_formatting.md` — Slack mrkdwn rules (always-loaded)
- `09_schedules.md` — schedule CRUD + admin checks
- `10_semantic.md` — semantic metric views
- `11_data_access_requests.md` — `request_data_access` tool usage (submitting a new request; not the reviewer approve/reject flow, which bypasses skills/routing entirely — see architecture.md "Data Access Requests")
- `12` — retired (RFC-011): the tool it described no longer exists; the number is not reused
- `13_pr_reminders.md` — `check_pr_approvals` / `schedule_pr_reminder` tool usage (see architecture.md "PR Review Reminders")
- `14_dataset_sync.md` — `list_synced_datasets` / `sync_dataset` / `schedule_dataset_sync` tool usage (see architecture.md "Synced Datasets")
- `15_characters.md` — `list_characters` / `add_character` / `update_character` / `remove_character` tool usage (see architecture.md "Characters")
- `16_channel_analysis.md` — `check_channel_access` / `read_channel_messages` / `read_channel_file` tool usage (see architecture.md "Channel Analysis")
- `17_bot_settings.md` — `get_thinking_animation` / `update_thinking_animation` tool usage (see architecture.md "Thinking Animation")
- `18_data_platform_repo.md` — not instructions for the model but **settings read by code**: the `config` block names the data-platform repository, its base branch and the two files the access-control pull requests edit (see architecture.md "Data Access Requests"). Keep it out of every bot's `settings.skills`
- `19_access_request_review.md` — like 18, **read by code**: the text under its first `---` line is the system message of the model that reviews each submitted data access request against the existing rules and the synced locations / tags (see architecture.md "Data Access Requests"); edit it and sync to change what the review looks for. Above that line, its `ticket-instructions` block is the system message of the separate call that compares a request with its ticket. Keep it out of every bot's `settings.skills`
- `20_linear.md` — the `linear__*` tools: reads, and creating / editing where the connection's scopes allow it (see architecture.md "Agent Loop Invariants"); a bot needs `linear` in its `settings.skills` and a grant

## Required Frontmatter

Every skill file must start with:

```yaml
---
name: <kebab-case-unique-name>
always: <true|false>
description: <one sentence starting with "Use when...">
---
```

- `name` must be unique across all skills; it's what a bot's `settings.skills` list names
- `always: true` loads the skill on every request regardless of routing
- `description` is the only text the router model sees when selecting skills — write it precisely

## Content Guidelines

- Write SQL examples as fenced code blocks with the `sql` language tag
- Reference actual table/column names from the Databricks `system` catalog or `information_schema`
- Include the exact column names the agent should SELECT, not just prose descriptions
- Keep skills focused on one domain area; do not combine unrelated query domains

## Routing Behavior

- Router model is `gpt-6.1-sol` by default (`ROUTER_MODEL` env var)
- Router receives: skill descriptions + the user's question + last few conversation turns
- If the router errors or its reply is unusable, all enabled skills are loaded (fail-open), but none counts as routed, so no character is picked from them. An empty `skills` list from the router is a valid answer (a greeting needs none): only the always-loaded skills load
- The per-bot `settings.skills` list in Supabase gates which routed (`always: false`) skills the router may pick; an empty or missing list = none, and `always: true` skills load for every bot. A new skill is in no bot's list until an operator adds its name (`/add-skill`)

## Updating Skills

Git is the source of truth, but running services read only the Supabase `agent_skills` table (`service/skills/loader.py`), one SELECT per request. There is no fallback to the files in the image: if the table is empty the request fails, so the table must be synced before a deploy that needs it.

- **Deployed:** merge to `master` — the *DB Migrate* workflow runs `make skills-sync` on `development`, then `staging`, replacing the table with the files (deleting rows whose file is gone). No image tag, no redeploy. Revert the commit to roll back.
- **Local:** edit the file, then run `make skills-sync` with `SUPABASE_DB_URL` pointing at the database your local services use. The edit applies on the next request. (docker-compose no longer mounts the skills folder.) Use your own Supabase project for this: a sync replaces the whole table, so running it against the shared `development` database changes the skills for everyone there until CI's next sync.
- The sync refuses to run with no files, a duplicate `name`, a file without a frontmatter `name`, or a routed (`always: false`) skill without a `description`.
