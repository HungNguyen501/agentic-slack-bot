# RFC-008: Per-bot settings in one JSON column

*The thinking animation's two columns on `bots` become one `settings` JSON document, so the next per-bot setting is a new key and not a new column*

| | |
|---|---|
| Status | Implemented |
| Authors | hungnguyen (requester), drafted with Claude |
| Reviewers | hungnguyen (requester). No other reviewer is recorded; the owners of the Supabase project and of the `ansible-infra` rollout have not been recorded as having read section 7 |
| Created | 2026-12-09 |
| Review deadline | n/a (decided 2026-12-09) |
| Serves | no new PRD requirement: users get what they get today. It protects [PRD-007](../prd/PRD-007-thinking-animation.md) FR-7, FR-8 (behaviour unchanged), NFR-2 (a stored value cannot break the placeholder) and NFR-4 (no half-saved setting). The extensibility goal (G1 below) is stated here and has no PRD requirement |
| Depends on | [RFC-007](RFC-007-thinking-animation.md) |
| Supersedes | [RFC-007](RFC-007-thinking-animation.md), its storage decision only: section 4.3 (data model), section 5 option A (two columns) and section 7 (migration). Everything else in RFC-007 (tools, flows, authorisation, failure behaviour of the placeholder, AC-1 to AC-15) stays in force. RFC-007's own status changes to `Superseded by RFC-008` when this RFC is `Accepted`, not before |
| Size | Mini |

## 1. Summary

RFC-007 stored the thinking animation as two columns of `bots` (`thinking_emoji`, `thinking_enabled`, migration V18). Every further per-bot setting would add columns the same way, widening the table and the one query that reads a bot. This RFC stores all per-bot settings in one `settings jsonb` column, namespaced by feature (`{"thinking": {"emoji": ":eyes:", "enabled": false}}`), moves the two existing values into it, and drops the two columns once no running image reads them. The trade-off is weaker typing in the database: each setting's rules are written twice (code and a check constraint), and the type of a value is no longer a column type.

## 2. Context

Facts about the code as of `master` (a36ce39), taken from [RFC-007](RFC-007-thinking-animation.md) and checked against `src/bots/`, `worker/tasks.py` and V18:

- V18 added `thinking_emoji text not null default ':pepe-pray:'` (with a check constraint) and `thinking_enabled boolean not null default true`. It is merged, so the *DB Migrate* workflow has applied it to `development` and `staging`; Flyway never re-runs or lets us edit an applied migration ([database.md](../../.claude/rules/database.md) "Migrations").
- `BotsConfigs.SELECT_BOT` lists both columns; `_row_to_config` maps them onto `BotConfig.thinking_emoji` / `thinking_enabled`. The receiver, worker and scheduler all run this query, so a column missing in the database fails every bot lookup (RFC-007 section 4.4).
- `SupabaseBotRepository.update_thinking_animation` changes only the given values in one atomic `UPDATE ... COALESCE(...) RETURNING`, so two admins changing different values at once both keep their change (RFC-007 section 11).
- The default emoji is written twice: in the column default and in `BotsConfigs.DEFAULT_THINKING_EMOJI`; the V18 comment says to keep them in step, and RFC-007 section 9 lists it as a risk.
- The rule "all per-bot configuration lives in the `bots` table; new fields belong there with a migration" ([architecture.md](../../.claude/rules/architecture.md) "Bot Config") says nothing about the shape of that field.

## 3. Goals and non-goals

### Goals

- G1: A new per-bot setting needs no new column and no change to `SELECT_BOT`: it is a key in `settings`, a field on a core model and, if wanted, a check constraint.
- G2: Behaviour is unchanged for users and admins (PRD-007 FR-1 to FR-10): same tools, same replies, same placeholder.
- G3: A value stored by hand, or by a later version of the code, cannot stop a bot from answering, and a change to one setting never loses another (PRD-007 NFR-2, NFR-4).
- G4: The default of a setting is written in one place, the code.

### Non-goals

- Changing what an admin can set, the tools, the skill file or who may call them (RFC-007 stays as it is).
- Moving per-bot values that already have a home, such as `enabled_skills`, `admin_users` and the Vault secret ids. They are not settings an agent tool edits, and `admin_users` is used in SQL by other code. Moving them would be its own change.
- A generic "set any setting" agent tool. Each setting keeps its own tool and its own validation.
- A history of changes (PRD-007 NFR-5 stays a log line).

## 4. Proposal

### 4.1 Overview

One column, `bots.settings jsonb not null default '{}'`, holds a document with one object per feature. A key that is absent means "the default", so `{}` is an unconfigured bot (PRD-007 FR-8) and the default exists only in `BotsConfigs`. The core exposes the document as a frozen `BotSettings` dataclass; the adapter parses the JSON into it, falling back to the default for any value that is not valid, and writes changes with one `jsonb` merge statement. The two V18 columns are copied into `settings` by V19 and dropped by V20, a release later.

### 4.2 Components and data flow

Layer placement: feature `bots/`, already in the layered layout. No new package, no module under `agent/` or `connectors/db/`.

| Layer | Change |
|---|---|
| `bots/core/` | `BotSettings` (frozen: `thinking: ThinkingAnimation`, defaulting to `BotsConfigs.DEFAULT_THINKING_EMOJI` and on); `BotSettingsChange` / `ThinkingChange(emoji, enabled, reset)` (what an update asks for); `BotConfig` drops `thinking_emoji` / `thinking_enabled` and gains `settings: BotSettings`; port method `BotRepository.update_settings(bot_id, change) -> BotSettings` replaces `update_thinking_animation`; `BotSettingsService.update_thinking_animation` keeps its signature and builds a `ThinkingChange` |
| `bots/infra/` | `SupabaseBotRepository` selects `b.settings`; a private parser turns the document into `BotSettings` (a value that fails the rules of `core/thinking.py` falls back to the default and logs a warning); `update_settings` runs the statement in 4.3 |
| `bots/presentation/` | Not affected: the handlers call `BotSettingsService` with the same arguments |
| Composition | `worker/wiring.py` unchanged |
| Transport glue | `worker/tasks.py` reads `bot.settings.thinking.emoji` / `.enabled` where it read the two fields |
| Receiver, scheduler | Run `SELECT_BOT` as before; no new logic |

Read flow: `SELECT_BOT` returns `b.settings` → the parser builds `BotSettings` → `BotConfig.settings`. Change flow: tool → `BotSettingsService` (same checks as RFC-007) → `BotRepository.update_settings` → one `UPDATE`. Reset removes the `thinking` object instead of writing the defaults, so a reset bot follows the code default from then on; the observable result (default emoji, animation on, PRD-007 FR-4) is the same.

### 4.3 Interfaces and data model

Document shape (version 1; later settings add keys, nothing is renamed):

```json
{ "thinking": { "emoji": ":eyes:", "enabled": false } }
```

Each key inside `thinking` is optional. An unknown key, at either level, is ignored on read and kept on write, so a rolled-back image does not erase what a newer one stored.

**V19** (expand; additive, safe with the previous image):

```sql
alter table public.bots
add column if not exists settings jsonb not null default '{}'::jsonb;

-- Rows still at the defaults stay '{}'. Everything else carries over.
update public.bots
set settings = jsonb_build_object('thinking', jsonb_build_object('emoji', thinking_emoji, 'enabled', thinking_enabled))
where thinking_emoji <> ':pepe-pray:' or thinking_enabled is not true;

alter table public.bots
add constraint bots_settings_is_object check (jsonb_typeof(settings) = 'object'),
add constraint bots_settings_thinking_valid check (
    settings -> 'thinking' is null
    or (
        jsonb_typeof(settings -> 'thinking') = 'object'
        and (
            settings #> '{thinking,emoji}' is null
            or (jsonb_typeof(settings #> '{thinking,emoji}') = 'string' and settings #>> '{thinking,emoji}' ~ '^:[a-z0-9_+''-]{1,40}:$')
        )
        and (settings #> '{thinking,enabled}' is null or jsonb_typeof(settings #> '{thinking,enabled}') = 'boolean')
    )
);
```

The regex equals `BotsConfigs.THINKING_EMOJI_RE`, as in V18, and each names the other in a comment. The constraint is added after the backfill, so the backfill is checked by it (V18's own check already guarantees the old values are valid names). The operators `?` and `?|` are not used: a JDBC-based tool can read `?` as a parameter marker.

**V20** (contract; a separate pull request, merged only after the image that reads `settings` runs everywhere):

```sql
alter table public.bots drop column if exists thinking_emoji, drop column if exists thinking_enabled;
```

**Update statement** (adapter). A change is one statement, so it keeps the guarantee of RFC-007 section 11: under Postgres's default isolation a concurrent update waits for the row lock and recomputes the `SET` expression on the newest row, so two admins changing different keys both persist.

```sql
UPDATE bots
SET settings = CASE
    WHEN %(reset)s THEN settings - 'thinking'
    ELSE jsonb_set(settings, '{thinking}', COALESCE(settings -> 'thinking', '{}'::jsonb) || %(patch)s, true)
END
WHERE id = %(bot_id)s AND active = TRUE
RETURNING settings
```

`%(patch)s` is a JSON object holding only the keys the admin gave, passed as a bound `Jsonb` parameter. The section name is a constant in the adapter, never input. A request that matches no active row raises `BotNotFoundError`, as today.

Agent surface, Redis keys, environment variables, queue jobs: none change. The constants for the document (key names) are attributes of `BotsConfigs`.

Files the implementing change also updates: `CLAUDE.md` "Data Models" (the `bots` entry), `.claude/rules/architecture.md` "Thinking Animation", the tests under `tests/bots/` and `tests/worker/test_tasks.py`, and the `.sqlfluff` ignore list if `make lint-sql` flags `settings`.

### 4.4 Failure behaviour

| Failure | What happens |
|---|---|
| Image rolled out before V19 | Every bot lookup (receiver, worker, scheduler) fails on the missing `b.settings`. Prevented by the order in section 7. |
| V20 applied while an image that selects the old columns still runs | Every bot lookup of that image fails. Prevented by merging V20 only after the rollout is complete everywhere. |
| A value in `settings` is not valid (a constraint was dropped, or written as `NOT VALID`) | That value falls back to the default and a warning names the bot and the key; the request is answered. Other values in the document are kept. |
| `settings` holds a key this version does not know | Ignored on read, kept by every update. |
| Database down while saving | The tool reports an error; the old document stays (one `UPDATE`). |
| Two admins change different settings at once | Both changes persist (single statement, section 4.3). Two admins changing the same key: the later write wins, as with a column. |
| Bot no longer active | The tool says so; nothing is written. |

## 5. Alternatives considered

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: One `settings jsonb` document, namespaced by feature | The proposal | New setting needs no column and no change to the bot query; default lives only in code; absent key = default; one atomic merge statement; the table stays the home of per-bot configuration | The database no longer types each value; each setting's check constraint is hand-written SQL; the document can hold shapes the code does not expect, so the read must be tolerant; harder to query across bots by one value | Chosen: meets G1 to G4 with one column and no new table, port or wiring |
| B: Keep adding columns (status quo) | One column per setting, as V18 did | Typed values, `not null`, defaults and checks in the column definition; trivial SQL | The table and `SELECT_BOT` grow with every setting; each setting repeats its default in SQL and code; the bot query is read by three services, so each addition has a rollout-order risk | The requester asked for a design that scales to more settings |
| C: Key-value table `bot_settings(bot_id, key, value jsonb)` | Rows instead of a document | Per-key rows, per-key timestamps, no merge statement | A second query or join on every request by three services; a new table, port and adapter; the rule that per-bot configuration lives on `bots` would need an exception; no atomic read of all settings | More machinery than the need; reads get slower and more complex |
| D: One JSON column per feature (`thinking jsonb`, `schedule_defaults jsonb`, ...) | Group by feature, but as separate columns | Per-feature constraints and defaults stay simple | The same widening of the table and `SELECT_BOT`, one column per feature instead of per value | Moves the problem one level up |
| E: Do nothing | Two columns stay | No work, no risk | Every later setting repeats the cost above | Fails G1 |

## 6. Cross-cutting concerns

| Concern | Impact and handling |
|---|---|
| Security | Who may read or change a setting is unchanged (RFC-007 section 6). The write is parameterised: the section name is a constant and the patch is a bound JSON value, so nothing an admin types reaches the SQL text. A value is validated by `normalize_emoji` before the write and by the check constraint after it. Write access to `bots` already controls the bot's Vault secret ids, so the extra freedom of a JSON document adds no new class of access. |
| Privacy and compliance | Not affected: the document holds an emoji name and a switch, as before. |
| Reliability | No new service or dependency. The read adds no query. A bad stored value degrades to the default with a warning; it never fails a request. The risk that moves is rollout order (section 7), which already existed for V18. |
| Observability | The INFO line per change (`bots.tools`: bot, emoji, enabled, user) stays. New: a WARNING when a stored value is replaced by its default on read. |
| Performance and capacity | One `jsonb` column of tens of bytes replaces two small columns in a query that runs once per request per service. Not measurable. |
| Cost | Not affected: no model call. |
| Compatibility | V19 is additive: the previous image ignores `settings` and keeps reading its two columns. `BotConfig` loses two fields (callers: `worker/tasks.py`, `BotSettingsService`, tests) and the port method is renamed; both are inside this repo. RQ job paths, Redis keys and the button `value` contract are unchanged. |

## 7. Migration and rollout

1. **Expand.** Merge the pull request with V19 and the new code. The *DB Migrate* workflow applies V19 to `development`, then `staging`; V19 is applied to any other environment by whoever runs `make db-migrate` there (not recorded). Verify: `make db-migrate-info` shows V19, and a bot customised under V18 has its values in `settings` (AC-1).
2. **Roll out the image** with the code that reads `settings` (tag via *Create Tag*, rollout by the `slack_bot_deploy` role of `ansible-infra`; no change to `docker-compose.yml` or environment variables, so no change is needed there). Order matters: the image must not go before V19. Do not change a bot's thinking setting while the rollout is in progress; a change made by the previous image after V19 went to the old columns and is not copied again.
3. **Contract.** After the image runs in every environment and has done so for one working day (so a rollback to the previous image is no longer wanted), merge V20 in its own pull request. Verify: the two columns are gone and a request is answered (AC-8).

Rollback:

- Before V20: roll the image back. The previous image reads the old columns, which V19 left in place. A setting changed while the new image ran is in `settings` only and is lost to the previous image; ask the admin to set it again. V19 can stay.
- After V20: rolling the image back needs the columns again. Add them in a new migration and copy the values out of `settings`; there is no automatic path. **V20 is the point after which rollback of the image to the V18-era code is no longer possible without a forward migration.** No user data is lost: the values are in `settings`.

## 8. Acceptance criteria

RFC-007 AC-1 to AC-12 and AC-14 to AC-15 describe behaviour at the Slack interface and continue to hold; they are run again against the new storage. AC-13 (a bad value is rejected by the database) is replaced by AC-4 below. The criteria here cover what this change adds.

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | Given a database at V18 where bot A has `:eyes:` with the animation off and bot B was never configured, when V19 is applied and the new image runs, then bot A's next placeholder is `:eyes:` and stays one emoji, and bot B's is `:pepe-pray:` and grows | PRD-007 FR-7, FR-8 |
| AC-2 | Given V19 applied and the previous image still running, when someone mentions a bot, then the request is answered with the placeholder the old columns hold | PRD-007 FR-8 |
| AC-3 | Given two admins of one bot, when one changes the emoji and the other turns the animation off at the same moment, then a later read shows both changes | PRD-007 NFR-4 |
| AC-4 | Given a direct write to `bots.settings` of a document that is not an object, an emoji that is not a name of at most 40 characters, an emoji that is not text, or `enabled` that is not true or false, then the database rejects the write | PRD-007 NFR-2 |
| AC-5 | Given a `settings` document with a value the code cannot use (written around the constraint), when someone mentions the bot, then the request is answered, that value is the default, and a warning names the bot and the key | PRD-007 NFR-2 |
| AC-6 | Given a `settings` document that holds a key the code does not know, when an admin changes the emoji, then the unknown key is still in the document | PRD-007 NFR-4 |
| AC-7 | Given a customised setting, when an admin resets it, then a read shows `:pepe-pray:` and on (PRD-007 FR-4), and the stored document has no `thinking` object | PRD-007 FR-4 |
| AC-8 | Given V20 applied, then `bots` has no `thinking_emoji` or `thinking_enabled` column and a mention is answered with the stored setting | PRD-007 FR-7, FR-8 |

Release checklist (needs a person or another machine):

- [ ] On a throwaway Postgres, apply V18, set one bot's values, apply V19 and V20, and try the invalid writes of AC-4. The repo's migration tests (`tests/migrations/`) run real SQL only for data-rewriting migrations and need `MIGRATION_TEST_DB_URL`; V19 rewrites rows, so it gets one. The SQL in section 4.3 has not been run yet. Owner: not recorded.
- [ ] Confirm that every environment, production included, has V19 applied before its image is rolled out. Owner: whoever deploys the bot.
- [ ] Merge V20 only after the image runs everywhere. Owner: whoever deploys the bot.

## 9. Risks and open questions

| Item | Type | Owner | Needed by |
|---|---|---|---|
| V20 merged while an older image is still running breaks every request of that image | risk | whoever deploys the bot | before V20 |
| A change made through the previous image between V19 and the rollout is not copied again | risk (low: a short window, one value) | whoever deploys the bot | each release |
| Each new setting with a database check needs its own hand-written constraint, and its rules exist in SQL and in code. Should later settings be validated in code only, and is that enough for PRD-007 NFR-2-style guarantees? | open | (open) | before the second setting is added |
| `get_by_id` still decrypts both Vault secrets to read settings for `get_thinking_animation` (RFC-007 section 9) | risk (low) | (open) | if it ever matters |
| PRD-007 D1 says "two columns of its own row"; that describes storage, and goes stale when this RFC is accepted. The requirement behind it (per bot, not per workspace) is unchanged | open | hungnguyen | the implementing pull request |

## 10. Decision

- Outcome: Accepted
- Date: 2026-12-09
- Approved by: hungnguyen, 2026-12-09 (PRD-007 is already `Approved`). No review by the owners of the Supabase project or the `ansible-infra` rollout is recorded
- Deciders: hungnguyen
- Rationale: option A, one `settings` JSON column namespaced by feature, meets G1 to G4 with no new table, port or wiring, and the next setting costs a key and not a column (section 5)
- Dissent: none recorded
- PRD requirements updated: none. PRD-007 D1's wording "two columns of its own row" is to be updated in the implementing pull request (section 9)

## 11. Implementation notes

2026-12-09, V19 and the code (this pull request; V20 is not in it, as section 7 requires):

- Added: `src/migrations/V19__bots_settings.sql`; `BotSettings`, `BotSettingsChange`, `ThinkingChange` and `BotConfig.settings` in `bots/core/models.py`; `BotRepository.update_settings` in place of `update_thinking_animation`; the document parser and the merge `UPDATE` in `bots/infra/supabase_bots.py`; the document's key names in `BotsConfigs`; `worker/tasks.py` reads `bot.settings.thinking`. The tool handlers and `BotSettingsService.update_thinking_animation` kept their signatures.
- `BotSettingsChange.thinking` is required while `thinking` is the only setting, so an update always has something to change; it becomes optional when a second setting is added (found in code review: a branch for "no change" could not be reached).
- A `thinking` object that holds only some keys is valid (the others are the defaults), so a change to a bot with an empty document creates `{"thinking": {"enabled": false}}`, not both keys.
- Checked on a throwaway Postgres 16 (`tests/migrations/test_v19_bots_settings.py`, 35 tests, run with `MIGRATION_TEST_DB_URL`): the backfill, every rejected and accepted document of AC-4, and the adapter's update SQL (AC-6, AC-7). The release-checklist item about running V19 on a throwaway Postgres is therefore done for V19's own SQL; it was not run against Supabase. AC-3 was checked outside the test suite with two sessions on one row: the second `UPDATE` waited for the first and both keys were stored.
- Changed after the pull request's review (2026-12-09), two deviations from sections 4.3, 4.4 and 7:
  - **V19 carries a trigger** (`bots_sync_thinking_columns`) that copies a change made through the V18 columns into `settings`, and a change made through `settings` into the columns, until V20. It closes the window that section 7 and the risk table of section 9 accepted: a change through the previous image between V19 and the rollout is no longer lost, and a rolled-back image sees the current values. When a statement changes both, `settings` wins. The cost is a second copy of the defaults in SQL and one more object V20 must drop first: V20 is `drop trigger bots_sync_thinking_columns on public.bots; drop function public._bots_sync_thinking_columns();` and then the two columns. The instruction "do not change a bot's thinking setting while the rollout is in progress" is no longer needed. Tested on Postgres 16, including a wrong-typed document, which the check still refuses.
  - **A reset removes only the `emoji` and `enabled` keys** (and the `thinking` object when nothing else is in it), not the whole object, so a key of it this version does not know is kept, as section 4.4 promises. Section 4.3's statement and the text of AC-7 describe the usual case, where nothing else is stored.
- Not yet done at that point: V20; AC-1 and AC-2 on a deployed environment; the rollout checks of section 7.

2026-12-12, V20 (its own pull request, as section 7 requires):

- Added `src/migrations/V20__drop_bots_thinking_columns.sql`: it drops the trigger `bots_sync_thinking_columns`, its function `_bots_sync_thinking_columns()` and then the columns `thinking_emoji` and `thinking_enabled` (the function names the columns, so it goes first; V18's check on `thinking_emoji` goes with its column). The statements use `if exists`, so running it again is safe. `CLAUDE.md` "Data Models" and `.claude/rules/architecture.md` "Thinking Animation" no longer mention the columns or the trigger as live.
- `tests/migrations/test_v20_drop_bots_thinking_columns.py` runs V18, V19 and V20 on a throwaway Postgres (AC-8: the columns and the trigger are gone, the copied value and the checks on `settings` remain). It was written but **not run** in the session that added it: no Postgres server was available. Run it with `MIGRATION_TEST_DB_URL` before merging.
- The code needed no change: nothing selects the columns since V19's pull request (`BotsConfigs.SELECT_BOT` is asserted not to name them).
- This pull request must be merged only after the image that reads `settings` runs in every environment (section 7, step 3). The status is `Implemented` on the assumption that this holds; AC-1 and AC-2 on a deployed environment are still to be confirmed by whoever deploys the bot.

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-12 | Status `Implemented`; implementation notes for V20 | V20 drops the two V18 columns and the sync trigger, as sections 4.3 and 7 planned |
| 2026-12-09 | Implementation notes: sync trigger in V19 and a narrower reset | Pull request review: a change made between V19 and the rollout was lost, and a reset deleted unknown keys of the `thinking` object |
| 2026-12-09 | Implementation notes (section 11) for V19 and the code | Records what was built and checked |
| 2026-12-09 | Status `Accepted`; Decision section filled; reviewer and deadline rows updated | Approved by hungnguyen in the session. No change to the design, the criteria or the open items of section 9 |
| 2026-12-09 | First version, `Draft` | Requested by hungnguyen: two columns per setting do not scale; one JSON column should hold all of a bot's settings. RFC-007 was `Accepted` and V18 merged, so this is a superseding RFC, per [planning-docs.md](../../.claude/rules/planning-docs.md) "Lifecycle". Checked against `bots/core/`, `bots/infra/supabase_bots.py`, `worker/tasks.py`, V18 and PRD-007. The RFC checklist was applied by the author; no cold read by a clean-context reader has been done, and the SQL has not been run |
