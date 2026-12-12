# RFC-007: Thinking animation as a per-bot setting changed through the agent

*The placeholder emoji and its animation move from a constant in the worker to two columns of the bot's row, changed by admin-only agent tools*

| | |
|---|---|
| Status | Superseded by RFC-008 (its storage decision only; see below) |
| Authors | hungnguyen (git author of the change) |
| Reviewers | hungnguyen (requester and git author); the owners of the Slack apps and the Supabase project are not recorded as reviewers |
| Created | 2026-12-07 |
| Review deadline | n/a (decided 2026-12-07) |
| Serves | [PRD-007](../prd/PRD-007-thinking-animation.md) FR-1 to FR-10, NFR-1 to NFR-6 |
| Depends on | [RFC-006](RFC-006-channel-analysis.md) (the read-only tool policy after channel content, FR-9 reuses it) |
| Supersedes | none |
| Size | Mini |

PRD-007 is `Approved`, which the gate for `Accepted` needs (planning-docs.md, "Order and gates"). Both documents were written after the code, which is already on the branch; see the revision log.

## 1. Summary

The thinking placeholder is a constant in `worker/tasks.py` (`:pepe-pray:`, one more each second). This RFC makes the emoji and an on/off switch two columns of the `bots` row, read with the bot on every request and changed by two admin-only agent tools (`get_thinking_animation`, `update_thinking_animation`). The main trade-off is that the speed stays fixed: it is bounded by Slack's shared message-edit limit, so exposing it would only let an admin hurt every conversation of the workspace.

## 2. Context

- `reply_to_mention` posts `:pepe-pray:` the moment a job starts and a thread edits it every second (`_animate_thinking`) through a per-process throttle (`MIN_GLOBAL_UPDATE_GAP_SECONDS`). The answer then replaces the placeholder in place, or, with a character, new messages are posted and the placeholder is deleted. The `approve` / `reject` branch does the same. A scheduled question posts no placeholder.
- The emoji appears three times in the code. Changing it takes a deploy.
- The bot's row is read on every job (`bot_repository().get_by_id`), so a column on it reaches the worker with no cache to clear. The receiver and the scheduler read the same row through the same query.
- Admin tools already exist for schedules, dataset syncs and characters, gated by `bot.admin_users` in `dispatch.py`. After a run reads channel content, only `ToolPolicy.READ_ONLY_TOOLS` stay available ([architecture.md](../../.claude/rules/architecture.md) "Agent Loop Invariants").
- The placeholder is posted before the router picks skills, so it cannot depend on a character or on the question.

## 3. Goals and non-goals

### Goals

- An admin changes the emoji, turns the animation off or on, or resets it, from Slack, with no deploy (PRD-007 FR-1 to FR-4).
- Only that bot's admins can, and not after channel content was read or from a scheduled run (FR-5, FR-9, NFR-1).
- A stored value cannot break the placeholder, whoever wrote it (NFR-2).
- A bot nobody configures behaves as before (FR-8).

### Non-goals

- A speed setting, other frame shapes or text (PRD-007 non-goals).
- Checking the emoji against the workspace's emoji list (PRD-007 Q2).
- Moving the PR reminder's `:pepe-pray:` wording; it is a character's voice.
- A history of changes in the database (NFR-5 is a log line).

## 4. Proposal

### 4.1 Overview

Two columns on `bots`: `thinking_emoji text not null default ':pepe-pray:'` with a check constraint, and `thinking_enabled boolean not null default true`. `BotConfig` carries them. `BotSettingsService` in `bots/core` reads and changes them behind the existing `BotRepository` port; two tool handlers in `bots/presentation` parse arguments and format replies; `dispatch.py` gates the new `bot_settings` category by `admin_users`. The worker's two copies of the "post, then animate" code become `_start_thinking` / `_stop_thinking`, which read the setting from the bot.

### 4.2 Components and data flow

Layer placement (feature `bots/`, already in the layered layout, no new module under `agent/` or `connectors/db/`):

| Layer | Piece |
|---|---|
| `bots/core/` | `BotConfig` (+ `thinking_emoji`, `thinking_enabled`), `ThinkingAnimation`, `ThinkingAnimationError`, `BotsConfigs` (default emoji, shortcode pattern, wording), `thinking.normalize_emoji` (pure), `BotSettingsService`, `BotRepository.set_thinking_animation` (port) |
| `bots/infra/` | `SupabaseBotRepository`: the two columns in `SELECT_BOT`, `UPDATE bots ... WHERE id = %s AND active = TRUE` |
| `bots/presentation/` | `dispatch_bot_settings_tool` for `get_thinking_animation` / `update_thinking_animation` |
| Composition | `worker/wiring.py::bot_settings_service()`, passed to the tools as `ToolServices.bot_settings` |
| Transport glue | `worker/tasks.py::_start_thinking` / `_stop_thinking` / `_animate_thinking(…, emoji)` |

Change flow: admin asks → agent calls `update_thinking_animation(emoji?, enabled?, reset?)` → `dispatch_tool` refuses a non-admin (`user_id not in admin_users`, which also refuses a scheduled run, whose `user_id` is `None`) → the handler checks argument types → `BotSettingsService` rejects `reset` with a change, rejects an empty request, normalises the emoji (`hourglass` and `:Hourglass:` become `:hourglass:`; anything else raises), reads the stored values (not the job's copy), and writes both columns in one `UPDATE` → the reply says it applies from the next request. One log line records bot, emoji, on/off and user.

Use flow: the next job loads the bot, `_start_thinking` posts `bot.thinking_emoji`; if `thinking_enabled` it starts the animation thread with that emoji, otherwise no thread runs and the answer replaces the static placeholder as usual.

Service boundaries: the receiver and the scheduler only select two more columns; they run no new logic. Nothing is added to the queue and no job path changes.

### 4.3 Interfaces and data model

Migration `V18__bots_thinking_animation.sql`:

```sql
alter table public.bots
add column if not exists thinking_emoji text not null default ':pepe-pray:'
    check (thinking_emoji ~ '^:[a-z0-9_+''-]{1,40}:$'),
add column if not exists thinking_enabled boolean not null default true;
```

The default equals `BotsConfigs.DEFAULT_THINKING_EMOJI` and the check equals `BotsConfigs.THINKING_EMOJI_RE`; each is named in the other's comment. Every existing row takes the defaults, so behaviour does not change.

Agent surface (`AgentConfigs.TOOLS`, category `bot_settings`, new value of the `AgentTool` category type):

| Tool | Arguments | Who | Policy sets |
|---|---|---|---|
| `get_thinking_animation` | none | bot admin | `READ_ONLY_TOOLS` and `ADMIN_AUTHORED_TOOLS`: its output is only what an admin wrote, so it does not end the trust window of `ReadScope` |
| `update_thinking_animation` | `emoji?` string, `enabled?` boolean, `reset?` boolean | bot admin | neither: it is refused after channel content was read (FR-9) |

Agent skill: `17_bot_settings.md` (`always: false`), published by `make skills-sync` on merge. No new environment variable. Redis keys: none. Constants live in `BotsConfigs` (`core/configs.py`), as the layer rules require.

### 4.4 Failure behaviour

| Failure | What happens |
|---|---|
| Migration not applied, image rolled out | Every bot lookup (receiver, worker, scheduler) fails on the missing columns. Prevented by the rollout order in section 7. |
| Database down while saving | The tool reports an error; the old setting stays (one `UPDATE`). |
| Bot no longer active | The tool says the bot is no longer active; nothing is written. |
| A bad value written by hand | Rejected by the check constraint, so the placeholder never receives it. |
| An edit of the placeholder fails (Slack error, rate limit) | A rate limit backs off and continues; any other error stops the animation only. The answer is posted as before. |
| A custom emoji missing in the workspace | Slack shows the name as text. Accepted (PRD-007 Q2); the setting can be reset. |

## 5. Alternatives considered

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: Two columns on `bots`, changed by agent tools | The proposal | Follows "per-bot configuration lives on `bots`"; no new table, port or wiring beyond a small service; applies on the next request; bots in different workspaces differ | Touches the query the receiver and the scheduler run too, so the rollout order matters | Chosen: smallest change that meets the requirements |
| B: A workspace-wide table like `characters` | A new table, repository and tools | One setting for all bots | Bots can sit in different workspaces, where custom emoji differ; a table, a port and an adapter for two values; admin tools not scoped to the calling bot | The requester chose per bot (PRD-007 D1) |
| C: Make it a character's voice | Bind a placeholder to a character | Reuses an existing feature | The placeholder is posted before the router picks a character, so it cannot depend on one; a character's `persona` is for text the model writes | Cannot work without reordering the reply flow |
| D: Environment variable | One value for the whole deployment | No migration | Against the rule "never add per-bot env vars"; a change needs a redeploy | Fails PRD-007 G1 |
| E: Do nothing | Keep the constant | No work | A deploy for every change; the emoji can be missing in a workspace | Fails G1 and G2 |

## 6. Cross-cutting concerns

| Concern | Impact and handling |
|---|---|
| Security | Admin-only by `bot.admin_users` for reading and changing; a scheduled run has no requester and is refused; `update_thinking_animation` is not read-only, so injected text read from a channel cannot change it. The emoji is a validated name, never free text, so nothing like a mention or link can be injected into the placeholder. The write is scoped by `bot_id`, so an admin cannot change another bot. |
| Privacy and compliance | Not affected: the setting is an emoji name and a switch; the log line carries a Slack user ID, like the other admin tools. |
| Reliability | No new service or dependency. A change is one `UPDATE`; the read adds two columns to a query that already runs once per request. |
| Observability | One INFO log line per change (`bots.tools`: bot, emoji, enabled, user). Existing warnings for animation rate limits stay. No metric. |
| Performance and capacity | Edit rate unchanged (the shared throttle, one per second per process). The longest allowed name (40 characters plus a space) over a 600 s job stays near 25,000 characters, under Slack's 40,000. |
| Cost | Not affected: no extra model call. |
| Compatibility | Additive migration with defaults; old code ignores the columns, so migrating first is safe. `ToolServices` gains a field, built only in `worker/wiring.py` and the tests. `AgentTool.category` gains a value. RQ job paths unchanged. |

## 7. Migration and rollout

1. Merge to `master`: the *DB Migrate* workflow applies V18 to `development`, then `staging`, and syncs the agent skills (`17_bot_settings.md`) after Flyway. Verify: `make db-migrate-info` shows V18; the skill row exists.
2. Create the image tag and roll it out. Order matters: until V18 is applied, every service that reads a bot fails, so the image must not go first.
3. Verify in each environment: ask the bot for `get_thinking_animation` as an admin (default, animated); change it and mention the bot again.

Rollback: roll the image back; the old code ignores the columns, and V18 can stay. To undo a setting without code, ask the bot to reset it or update the row. The migration itself is not reversed (no `down` migration exists in this repo's Flyway use); dropping the columns is safe only after no running image reads them. There is no point of no return for users: no data is lost either way.

## 8. Acceptance criteria

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | Given an admin, when they ask for the thinking animation, then the reply names the emoji and says on or off | PRD-007 FR-1 |
| AC-2 | Given an admin, when they set `hourglass`, then the reply says it is saved as `:hourglass:` and applies from the next request; the next mention posts a placeholder `:hourglass:` that is edited to `:hourglass: :hourglass:`, and so on, until the answer replaces it | PRD-007 FR-2, FR-7 |
| AC-3 | Given an admin, when they set `🙏`, `two words` or a 41-character name, then the reply says it is not a Slack emoji name and a later read shows the old setting | PRD-007 FR-2 |
| AC-4 | Given an admin, when they turn the animation off, then the next mention posts one emoji that is never edited before the answer replaces it; when they turn it on, the animation is back, with the same emoji | PRD-007 FR-3, FR-7 |
| AC-5 | Given any setting, when an admin resets it, then the setting is `:pepe-pray:` and on | PRD-007 FR-4, FR-8 |
| AC-6 | Given a user who is not an admin of the bot, when they ask to read or change the setting, then the reply is "You are not authorized to change this bot's settings." and the setting is as before; a scheduled question asking the same is refused too | PRD-007 FR-5, NFR-1 |
| AC-7 | Given two bots, when an admin changes bot A, then bot B's next placeholder is unchanged | PRD-007 FR-6 |
| AC-8 | Given a mention being worked on, when an admin changes the setting meanwhile, then that run keeps its placeholder and the next run uses the new one | PRD-007 FR-6 |
| AC-9 | Given a bot never configured, when someone mentions it, then the placeholder is `:pepe-pray:` and grows | PRD-007 FR-8 |
| AC-10 | Given an `approve <id>` reply, when the bot works on it, then the same emoji and on/off setting apply as for a question | PRD-007 FR-7 |
| AC-11 | Given a request in which the bot read a channel, when the conversation asks to change the setting, then the change is refused and the setting is as before; reading the setting works | PRD-007 FR-9, NFR-1 |
| AC-12 | Given an admin's request with no emoji, no on/off and no reset, then the reply says there is nothing to change; given a reset together with an emoji, then the reply says it cannot be combined; neither stores anything | PRD-007 FR-10 |
| AC-13 | Given a stored emoji written directly in the database that is not a name of at most 40 characters, then the database rejects the write | PRD-007 NFR-2 |
| AC-14 | Given a failing edit of the placeholder, then the answer is still posted; given a failing save, then the admin is told and the old setting stays | PRD-007 NFR-4 |
| AC-15 | Given the longest allowed emoji, when the animation runs for 600 s, then every edit stays under 40,000 characters; and each change leaves one log line with bot, emoji, on/off and user | PRD-007 NFR-3, NFR-5 |

Release checklist (needs a person or another machine):

- [ ] On a throwaway Postgres, apply V18 and try an invalid `thinking_emoji` (AC-13). The repo's migration tests (`tests/migrations/`) cover data-rewriting migrations only, so no automated test runs this SQL. Owner: not recorded.
- [ ] In each Slack workspace, set the emoji to one that exists there and check it renders (PRD-007 Q2). Owner: whoever administers the Slack apps.

PRD-007 NFR-6 has no criterion: it states what is not affected.

## 9. Risks and open questions

| Item | Type | Owner | Needed by |
|---|---|---|---|
| Image rolled out before V18 breaks every request | risk | whoever deploys the bot | each release |
| V18's default and check duplicate `BotsConfigs` values; a change to one must change the other | risk | (open) | when either changes |
| A custom emoji missing in the workspace shows as text; checking needs `emoji:read` (PRD-007 Q2) | open | whoever administers the Slack apps | (open) |
| `get_by_id` decrypts both Vault secrets to read two columns for `get_thinking_animation` | risk (low) | (open) | if it ever matters: add a narrow read to the port |

## 10. Decision

- Outcome: Accepted
- Date: 2026-12-07
- Approved by: hungnguyen, 2026-12-07 (PRD-007 approved the same day). No review by the owners of the Slack apps or the Supabase project is recorded
- Deciders: hungnguyen
- Rationale: option A, two columns on `bots` changed by admin-only agent tools, is the smallest change that meets PRD-007 and follows the rule that per-bot configuration lives on `bots` (section 5)
- Dissent: none recorded
- PRD requirements updated: none

## 11. Implementation notes

The code was written before this RFC, in the same branch (`hungnguyen/botsettings`), and then reviewed with `/code-review`; the review changed the design in these ways, all now in the code and in this document:

- The emoji is capped at 40 characters, in the pattern and the check constraint. First version allowed 100: a 100-character name reaches Slack's 40,000-character limit in about 6.6 minutes of a 600 s job, and the animation would silently stop.
- The database check constraint was added, so a value edited by hand cannot make the placeholder post fail (the first version validated only in the tool).
- `update_thinking_animation` takes the bot's id, not its `BotConfig`: the job's copy is stale after a change and must not be used to build the new value.
- `:eyes` (no closing colon) is accepted like `hourglass`.
- `update_thinking_animation` no longer reads the row and writes both columns back (section 4.2, and the `UPDATE` of section 4.4's table, describe the first version). A review comment showed that two admins changing different values at once could undo each other, with several worker replicas running. The port method now takes `emoji` and `enabled` as optional, and the adapter runs one `UPDATE ... SET col = COALESCE(%s, col) ... RETURNING` for the given columns; a reset sends both. Observable behaviour (PRD-007 FR-2 to FR-4, FR-6) is unchanged.
- The reply text no longer states the one-second interval, which is a worker constant.
- Layer migration, no behaviour change: `_start_thinking` / `_stop_thinking` / `_animate_thinking` of `worker/tasks.py` (sections 4.1 and 4.2) are now `ThinkingService.start` / `ThinkingPlaceholder.stop` in `bots/core/thinking.py`, behind a `ThinkingMessages` port with a Slack adapter in `bots/infra/slack_thinking.py`, built in `worker/wiring.py`. The interval and the shared update gap are `BotsConfigs` attributes, and the gap's throttle lives on the service instance (one per worker process).

Tests: unit tests per layer (`tests/bots/{core,infra,presentation}`), dispatch and worker tests. AC-13 has no automated test (see the release checklist).

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-07 | Status `Accepted`; Decision section filled; the open item about PRD-007 being `Draft` removed | Approved by hungnguyen together with PRD-007. Not `Implemented` yet: AC-13 (the check constraint) has no automated test and its release-checklist items are open |
| 2026-12-07 | First version, written after the code | Retrofit to the PRD-first rule that reached the branch with master (#34). Statements about behaviour were checked against `bots/`, `worker/tasks.py`, `agent/dispatch.py`, `common/configs.py` and V18 |
| 2026-12-07 | Implementation note on the atomic update (section 11) | Review comment: concurrent admins could undo each other |
| 2026-12-09 | Status `Superseded by RFC-008`, which was accepted the same day. It replaces only the storage decision here (section 4.3 data model, section 5 option A, section 7 migration); the rest of this document, including AC-1 to AC-12 and AC-14 to AC-15, stays in force. No other text changed | RFC-008 is `Accepted` |
| 2026-12-09 | Pointer to [RFC-008](RFC-008-bot-settings-json-column.md), a draft that replaces the two columns of section 4.3 with one `settings` JSON column. Nothing else in this document changed | Accepted RFCs are not rewritten. The status becomes `Superseded by RFC-008` when RFC-008 is accepted |
