# RFC-009: Bot skills, admins and Slack app id in the `settings` document

*`enabled_skills`, `admin_users` and `app_id` move from three columns of `bots` into `settings`; `enabled_skills` becomes `skills`, a list, and existing bots get every skill*

| | |
|---|---|
| Status | Implemented |
| Authors | hungnguyen (requester), drafted with Claude |
| Reviewers | hungnguyen (requester), who accepted it on 2026-12-12. No other reviewer is recorded: the owners of the Supabase project, of the receiver and of the `ansible-infra` rollout have not been recorded as having read section 7 and the SQL in section 4.3 |
| Created | 2026-12-12 |
| Review deadline | n/a (decided 2026-12-12) |
| Serves | [PRD-008](../prd/PRD-008-bot-settings-consolidation.md) FR-1 to FR-14, NFR-1 to NFR-5. PRD-008 is `Approved` (2026-12-12), as the gate requires. Open points of the PRD that this RFC resolves as design choices are marked in section 9 |
| Depends on | [RFC-008](RFC-008-bot-settings-json-column.md) (`Implemented`, so the `settings` document and its checks exist) |
| Supersedes | none. RFC-008's non-goal "moving `enabled_skills`, `admin_users` and the Vault secret ids" is reversed for the first two, and for `app_id`, by this RFC; the Vault secret ids stay where they are. RFC-008 is not edited |
| Size | Standard |

## 1. Summary

A bot's configuration is split between three columns (`enabled_skills`, `admin_users`, `app_id`) and the `settings` document. This RFC stores them as the keys `skills`, `admin_users` and `app_id` of the document, copies the existing values in (every bot gets `skills` as the list of the names of all skills), and drops the columns in a second migration once no running image reads them. To keep an admin who an operator removes during the rollout from staying an admin (PRD-008 NFR-2), the old columns are not left as plain copies: V21 replaces them with **generated columns computed from `settings`**, so the previous image keeps reading correct values and the database refuses a write to them. The trade-off is a more unusual piece of SQL than RFC-008's sync trigger, in return for a window in which the two copies cannot disagree.

## 2. Context

Facts about the code as of `master` (34602ff, plus V20 and PRD-008 in review), checked against `src/bots/`, `receiver/app.py`, `agent/agent.py`, `agent/skills/loader.py`, `agent/pr_reminders/service.py` and the migrations:

- `bots.enabled_skills text[] not null default '{}'`, `bots.admin_users text[] not null default '{}'`, `bots.app_id text` (V1). No index or constraint on `app_id`; `get_by_app_id` takes the first match with `LIMIT 1`.
- `BotsConfigs.SELECT_BOT` selects the three columns and `settings`; `_row_to_config` fills `BotConfig.enabled_skills` (list), `admin_users` (frozenset) and `app_id` (text or `None`). The receiver, worker and scheduler all run this query.
- Callers: `agent/agent.py` reads `bot.admin_users` (admin gate, authorisation note, every tool dispatch) and `bot.enabled_skills`; `agent/skills/loader.py` restricts the routed skills with `if enabled_skills:` (an empty list means all); `receiver/app.py` resolves the bot with `get_by_app_id` and ignores events with `bot.app_id`; `agent/pr_reminders/service.py` skips the bot's own messages with `bot.app_id`.
- The `thinking` update (`SupabaseBotRepository.update_settings`) is one `UPDATE` that touches only the `thinking` key (`jsonb_set(settings, '{thinking}', ...)` or `settings - 'thinking'`), so other keys survive it.
- RFC-008 used the expand / contract pattern with a two-way sync trigger (V19, V20) so the previous image kept working and a change through either side reached the other.
- The requester states that no bot restricts its skills today (2026-12-12), and that `skills` is to be a list of what a bot may use, not the value `ALL` (PRD-008 D3). Neither is verified by a query; V21 checks the first.
- `agent_skills` (V13) has `name` (unique), `filename`, `always` and is filled by `make skills-sync`, which the *DB Migrate* workflow runs **after** Flyway. A skill is routed (offered to the router, and filtered by a bot's list) when `always` is false; `always` skills load for every bot. A new environment's first Flyway run therefore sees an empty `agent_skills`.
- Flyway applies each migration in a transaction, on push to `master`, to `development` then `staging` ([CLAUDE.md](../../CLAUDE.md) "Deployment"); other environments by whoever runs `make db-migrate`.

## 3. Goals and non-goals

### Goals

- G1: The three values are read from `settings` and from nowhere else once the second migration has run (PRD-008 FR-1 to FR-5, FR-13).
- G2: No bot changes behaviour on the day: each existing bot is given every skill that exists, and an empty list now means none (PRD-008 FR-5 to FR-8).
- G3: Between the two migrations, the admin list and the app id that the previous image reads can never differ from those in `settings` (PRD-008 NFR-2, NFR-3).
- G4: A wrong or missing value in the document cannot give anyone admin rights, and cannot stop the bot from answering (PRD-008 FR-2, FR-10, FR-11).
- G5: The thinking-animation update, and nothing else the agent can do, leaves the three values as they are (PRD-008 FR-9, NFR-1).

### Non-goals

- An agent tool to read or change `skills`, `admin_users` or `app_id` (PRD-008 non-goal). They stay database-only.
- Moving `id`, `active` and the Vault secret ids (PRD-008 non-goal).
- Validating skill names against `agent_skills`, or Slack user IDs against Slack. The database checks types, as RFC-008 does.
- A generic settings layer. Each setting keeps its parser and its check constraint.

## 4. Proposal

### 4.1 Overview

Three more keys in the `settings` document, at the top level, named for the setting:

```json
{ "skills": ["metadata", "jobs", "billing"], "admin_users": ["U08UQ1FG39S"], "app_id": "A08XXXXXX", "thinking": { "emoji": ":eyes:", "enabled": false } }
```

- `skills`: a list of skill names, the skills the bot may use. The router is offered only the routed ones in it; the always-loaded skills load for every bot, so their names in a list change nothing (V21 writes them anyway, to match "all skills"). Absent and `[]` both mean no routed skill (PRD-008 FR-7, FR-8), and a new bot starts with `[]`. The list is a snapshot: V21 fills it with every skill that exists, and a skill synced later is in no list until an operator adds it (PRD-008 D3, Q6).
- `admin_users`: a list of Slack user IDs. Absent means no admins.
- `app_id`: the Slack app id, a non-empty text. Absent means no Slack event reaches the bot (scheduled jobs still run it, as today with a null `app_id`).

Top-level keys, not an object per feature (see 5.2): these three are single values named for what they are, and RFC-008's "one object per feature" rule exists to group several values of one feature, which `thinking` has and these do not.

Delivery is three steps, like RFC-008. **V21** copies the values in, adds the checks and an index, and turns the three old columns into generated columns computed from `settings`. The **image** reads only `settings`. **V22**, after the image runs everywhere, drops the generated columns and their helper function.

### 4.2 Components and data flow

Layer placement: feature `bots/`, already layered. No new package, no module under `agent/` or `connectors/db/`.

| Layer | Change |
|---|---|
| `bots/core/` | `BotSettings` gains `skills: frozenset[str]` (default empty), `admin_users: frozenset[str]` (default empty) and `app_id: str | None` (default `None`); its docstring becomes "a bot's configuration kept in its settings document". `BotConfig` drops `enabled_skills`, `admin_users` and `app_id`. `BotsConfigs` gains the key names (`SETTINGS_SKILLS_KEY`, `SETTINGS_ADMIN_USERS_KEY`, `SETTINGS_APP_ID_KEY`), and `SELECT_BOT` selects `b.settings` and no longer the three columns. `BotSettingsChange` / `ThinkingChange`, the port and `BotSettingsService` are unchanged: nothing can change the new keys through them |
| `bots/infra/` | `_settings_from_document` parses the three keys, each with its own fallback and a warning in the format RFC-008 uses (section 4.4). `get_by_app_id` filters on `b.settings ->> 'app_id' = %s AND b.active = TRUE`. `update_settings` is unchanged |
| `bots/presentation/` | Not affected |
| Callers | `agent/agent.py`: `bot.settings.admin_users`, `bot.settings.skills`. `agent/skills/loader.py`: the parameter `enabled_skills` becomes `skills: frozenset[str]`, and `if enabled_skills:` is dropped, so the routed skills are always filtered by the list (an empty one selects nothing, and `select_skills` already returns early for an empty list without a model call). `receiver/app.py` and `agent/pr_reminders/service.py`: `bot.settings.app_id` |
| Composition roots, services | Not affected. The receiver still only verifies and enqueues (its bot lookup is the existing one); no job path, Redis key or button `value` changes |

Read flow: `SELECT_BOT` returns `b.settings` → the parser builds `BotSettings` → `BotConfig.settings`. There is no second flow: no code writes the three keys. An operator changes them with SQL on `settings`.

### 4.3 Interfaces and data model

**V21 (expand).** One transaction; it fails as a whole, and then nothing has changed. Written here as the design; it has not been run (section 9).

```sql
-- A generated column needs an immutable expression, and a subquery is not allowed in one, so the conversion is a function. It reads a
-- wrong-shaped value as empty instead of raising, so that the check constraints below, not this function, are what refuses it.
create or replace function public._bots_settings_text_array(document jsonb) returns text[] language sql immutable as $$
    select case when jsonb_typeof(document) = 'array' then array(select jsonb_array_elements_text(document)) else '{}'::text[] end
$$;

-- PRD-008 FR-6 / Q1: a bot with a list would be widened to every skill. Stop and decide rather than widen it. And the skills sync runs after
-- Flyway, so a new environment has an empty agent_skills: stop rather than give every bot an empty list.
do $$
begin
    if exists (select 1 from public.bots where cardinality(enabled_skills) > 0) then
        raise exception 'V21: a bot has a non-empty enabled_skills; decide what it gets (PRD-008 Q1)';
    end if;
    if not exists (select 1 from public.agent_skills) then
        raise exception 'V21: agent_skills is empty; run make skills-sync first (PRD-008 FR-6)';
    end if;
end
$$;

-- Copy. skills: every skill (the always-loaded ones too), in file order (PRD-008 FR-6). admin_users is written for every bot, so "no admins" is visible in the row;
-- app_id only when there is one.
update public.bots
set settings = settings || jsonb_strip_nulls(jsonb_build_object(
    'skills', (select to_jsonb(array_agg(name order by filename)) from public.agent_skills),
    'admin_users', to_jsonb(admin_users),
    'app_id', nullif(app_id, '')
));

alter table public.bots
add constraint bots_settings_skills_valid check (
    settings -> 'skills' is null
    or (jsonb_typeof(settings -> 'skills') = 'array' and not jsonb_path_exists(settings, 'strict $.skills[*] ? (@.type() != "string")'))
),
add constraint bots_settings_admin_users_valid check (
    settings -> 'admin_users' is null
    or (jsonb_typeof(settings -> 'admin_users') = 'array' and not jsonb_path_exists(settings, 'strict $.admin_users[*] ? (@.type() != "string")'))
),
add constraint bots_settings_app_id_valid check (
    settings -> 'app_id' is null or (jsonb_typeof(settings -> 'app_id') = 'string' and settings ->> 'app_id' <> '')
);

-- PRD-008 NFR-5: refuse to drop the originals unless the copy equals them.
do $$
begin
    if exists (
        select 1 from public.bots
        where admin_users is distinct from public._bots_settings_text_array(settings -> 'admin_users')
           or nullif(app_id, '') is distinct from settings ->> 'app_id'
    ) then
        raise exception 'V21: the copy into settings differs from the old columns';
    end if;
end
$$;

-- The old columns stay, for the previous image, but are now computed from settings: they cannot disagree, and a write to them is refused.
alter table public.bots drop column enabled_skills, drop column admin_users, drop column app_id;
alter table public.bots
add column enabled_skills text[] generated always as (
    case when jsonb_typeof(settings -> 'skills') = 'array' then public._bots_settings_text_array(settings -> 'skills') else '{}'::text[] end
) stored,
add column admin_users text[] generated always as (public._bots_settings_text_array(settings -> 'admin_users')) stored,
add column app_id text generated always as (settings ->> 'app_id') stored;

-- Serves the receiver's lookup, and refuses two active bots with one Slack app (today the first match wins, arbitrarily). PRD-008 FR-14.
create unique index bots_active_app_id_key on public.bots ((settings ->> 'app_id')) where active;
```

The generated `enabled_skills` keeps the previous image's behaviour: the list in `settings` (every skill, after the copy) is what the previous image reads, so it routes exactly what it routed before. A `skills` that is `[]` or absent in `settings` gives `{}`, which the previous image reads as "all": the one case where the two images differ, and only for a value an operator would have to write, or a bot they would have to insert, during the window (section 9).

Adding a skill later (operator SQL, also in the `/add-skill` text): `update bots set settings = jsonb_set(settings, '{skills}', coalesce(settings -> 'skills', '[]'::jsonb) || '"new-skill"') where not coalesce(settings -> 'skills', '[]'::jsonb) @> '"new-skill"'` (add `and id in (...)` for some bots only). Registering a bot (`/new-bot`) writes `'skills': []`, and the operator adds the skills the bot should use with the statement above.

**V22 (contract; its own pull request, merged only after the image that reads `settings` runs in every environment):**

```sql
alter table public.bots drop column if exists enabled_skills, drop column if exists admin_users, drop column if exists app_id;
drop function if exists public._bots_settings_text_array(jsonb);
```

The columns go first because they depend on the function.

**Parsing** (`bots/infra`). Each key has a fallback applied to the whole value, never to part of it, and a warning naming the bot and the key (as `_stored` does for `thinking`): `skills` not a list of texts (the text `ALL` is one such value) → empty; `admin_users` not a list of texts → empty; `app_id` not a non-empty text → `None`. Skill names are kept as written; the loader compares them case-sensitively, as today.

**Writes.** `update_settings` is the only writer in the code and touches only `thinking`. The three keys are written by operators with SQL (`update bots set settings = settings || '{"admin_users": [...]}'`, `jsonb_set`), and by the `/new-bot` insert.

Agent surface (tool schemas, categories, `ToolPolicy`), environment variables, Redis keys, RQ job paths and the button `value`: none change.

Files the implementing change also updates: `CLAUDE.md` ("Data Models" `bots` entry; "Skill System"), `.claude/rules/architecture.md` (`bot.admin_users` becomes `bot.settings.admin_users`), `.claude/rules/skills.md` (two lines), `.claude/commands/new-bot.md` (the `INSERT`, and its notes) and `.claude/commands/add-skill.md`; the tests listed in section 8.

### 4.4 Failure behaviour

| Failure | What happens |
|---|---|
| Image rolled out before V21 | Every bot lookup fails (the `settings` keys are absent, so no admins and no app id: the receiver refuses every event). Prevented by the order in section 7 |
| V22 applied while the previous image still runs | Every bot lookup of that image fails on the missing columns. Prevented by merging V22 only after the rollout |
| V21 finds a bot with a non-empty `enabled_skills`, an empty `agent_skills` (a new environment, where the skills sync has not run yet: run `make skills-sync` by hand, then re-run), a duplicate active `app_id`, or a value the checks refuse | The migration aborts, nothing changes, the *DB Migrate* job fails and the image is not rolled out. An operator fixes the data and re-runs |
| `admin_users` or `app_id` is missing from a document (an operator replaced `settings` whole) | No admins: every admin-only tool is refused (fails closed). No app id: Slack events no longer reach the bot; scheduled jobs still run |
| `skills` is missing, or written around the checks with a wrong shape | Read as no routed skill, with a warning for a wrong shape; the bot answers with the always-loaded skills only. It degrades, it does not stop, and no tool is gated by `skills` |
| A skill is synced after V21 | It is in no bot's list, so no bot routes it, and nothing reports it. An operator adds it with the statement in section 4.3 (PRD-008 Q6) |
| An operator writes `admin_users` or `app_id` through the old column during the window | Refused by the database ("can only be updated to DEFAULT"), so the mistake is loud instead of a silent revocation that never took effect |
| An operator writes `skills = []`, or inserts a bot with no `skills`, during the window | The new image loads no routed skill; the previous image, reading `{}`, loads all |
| The database is down | Unchanged from today: every lookup fails and the request errors out |

## 5. Alternatives considered

### 5.1 How the previous image keeps working until V22

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: Generated columns | V21 turns the old columns into columns computed from `settings` | One-way, so the copies cannot disagree; a write to an old column is refused loudly; no trigger to maintain or drop, V22 just drops columns; the previous image sees correct values, including a revoked admin | Less familiar SQL than a trigger; a helper function for the array conversion; a short exclusive lock while the columns are replaced; the `[]` case differs (section 4.4); not verified on a real database yet | Chosen: closes the revocation window (NFR-2) with the least moving parts |
| B: Two-way sync trigger (RFC-008's V19) | Plain columns stay; a trigger copies a change from either side to the other | Proven in this repo, with tests; the previous image could also write | Three values, a rename and a list ↔ `{}` mapping make the plpgsql about three times RFC-008's; a statement changing both sides needs a winner rule; the previous image never writes these columns, so the two-way part buys nothing | More code for a capability nobody needs here |
| C: Copy once, freeze edits by process | Copy in V21; tell operators not to edit admins during the rollout; compare before V22 | No new SQL objects | An admin removed in the old column during the window stays an admin in the new one, silently, and only a human check catches it (impact High, PRD-008 section 11) | Rests on people for the one case that must not fail |
| D: One migration and one deploy | Copy and drop in V21, image rolled out at once | No window, no second migration | Instances of the previous image still running fail every lookup (NFR-3); cannot roll the image back | Fails NFR-3 |

### 5.2 Layout of the document and shape of `skills`

| Option | Summary | Why not chosen |
|---|---|---|
| Top-level keys, `skills` always a list (chosen) | `{"skills": ["metadata", ...], "admin_users": [...], "app_id": "..."}` | Chosen: the three are single values; one type to check and to read, and the row shows exactly what the bot may use (the requester's decision of 2026-12-12). Cost: a snapshot, a new skill reaches no bot until listed (section 9) |
| One object per feature | `{"access": {"admin_users": [...]}, "slack": {"app_id": "..."}, "skills": {"enabled": [...]}}` | Invents three feature names for three values, and a second level to check; nothing groups them |
| `skills` is the text `ALL` or a list (this RFC's first draft, and the requester's first request) | `"ALL"` follows the skills table, a list restricts | A new skill reaches every bot with no work; but two types and a sentinel to check, parse and document, and an empty or absent value still needs a meaning. The requester chose the plain list; reinstating `ALL` later is an additive change (accept the text in the check and the parser) |

## 6. Cross-cutting concerns

| Concern | Impact and handling |
|---|---|
| Security | Who is an admin does not change: V21 copies the list and aborts if the copy differs. During the window the database refuses a write to the old column, so a revocation cannot be made in the place the new image no longer reads. An unreadable or missing admin list fails closed. No agent tool writes the three keys: `update_settings` is the only code that writes `settings`, and it touches only `thinking` (AC-8), so channel content cannot reach them either. New operator hazard: replacing the whole document with a plain `update ... set settings = '{...}'` now also erases the admin list and the app id (before, they were separate columns); it fails closed, and the `/new-bot` text says to merge with `||` or `jsonb_set`. Write access to `bots` was already the control over the bot's secrets, so the document adds no new class of access |
| Privacy and compliance | Not affected: the same Slack user IDs and app id, in the same table |
| Reliability | No new service. The bot query is the same query on one fewer column set. The lock taken by V21 on `bots` is short (a table of a few rows). Rollout order is the risk, as in RFC-008 (section 7) |
| Observability | Warnings on a fallback, naming the bot and the key. V21's two `raise exception` messages state the cause in the migration log. No new metric |
| Performance and capacity | The receiver's lookup moves from an unindexed column to an expression with a unique partial index. The table has a handful of rows, so no change is expected; NFR-4 is measured before and after (release checklist) |
| Cost | Not affected: no model call |
| Compatibility | V21 is additive for the previous image (same column names, same values, read-only). `BotConfig` loses three fields; the callers are listed in section 4.2 and are all in this repo. RQ job paths, Redis keys and the button `value` do not change (a job carries `bot_id`, not these values) |

## 7. Migration and rollout

1. **Before the pull request.** On each environment: `select id from bots where cardinality(enabled_skills) > 0` (expected: no rows, PRD-008 Q1), `select count(*) from agent_skills` (expected: more than 0, else run `make skills-sync` first) and `select app_id, count(*) from bots where active and app_id is not null group by 1 having count(*) > 1` (expected: no rows). V21 repeats these checks and aborts, so they only save a failed job.
2. **Expand.** Merge the pull request with V21 and the code. *DB Migrate* applies V21 to `development`, then `staging`; any other environment by whoever runs `make db-migrate` there (not recorded). Verify: `make db-migrate-info` shows V21; for every bot `settings` has `skills` (the names of all skills), `admin_users` and, where it had one, `app_id`; and an `update bots set admin_users = ...` is refused.
3. **Roll out the image** (tag via *Create Tag*, rollout by the `slack_bot_deploy` role of `ansible-infra`; no change to `docker-compose.yml` or environment variables). The image must not go before V21. From V21 on, an operator edits only `settings`.
4. **Measure** the lookup (NFR-4) and compare an admin-only request on the previous and new image (NFR-2).
5. **Contract.** After the image runs in every environment for one working day, merge V22 in its own pull request. Verify: the three columns are gone and a mention is answered (AC-14).

Rollback:

- Before V22: roll the image back. The previous image reads the generated columns, which follow `settings`, so it sees every change made since V21, including a removed admin. V21 can stay.
- **After V22 the image cannot go back to the previous code** without a forward migration that adds plain columns and copies the values out of `settings`. No data is lost: the values are in `settings`. V22 is the irreversible point.
- V21 itself is not undone by a down migration (Flyway Community has none). If it must go, a new migration re-adds plain columns from the generated ones and drops the checks and the index.

## 8. Acceptance criteria

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | Given a bot whose admins before V21 are A and B, when the new image runs, then A and B are served and a non-admin C is refused by an admin-only tool (a schedule list) | PRD-008 FR-1 |
| AC-2 | Given a bot whose `settings` has no `admin_users`, or one written around the checks with a wrong shape, when anyone calls an admin-only tool, then it is refused for everyone and, for the wrong shape, a warning names the bot and the key | PRD-008 FR-2, FR-11 |
| AC-3 | Given two active bots with different app ids, when an event with the first app id arrives, then the first bot answers; an unknown app id, and the app id of an inactive bot, get the existing "no active bot" refusal | PRD-008 FR-3 |
| AC-4 | Given a message carrying the bot's own app id, when it arrives as an event or is found in a PR-reminder channel scan, then it starts no job and does not keep a PR in the window | PRD-008 FR-4 |
| AC-5 | Given `skills` lists `billing`, when a question fits `billing`, then it may be picked; given a list without it, then it is not, and the always-loaded skills are in the prompt | PRD-008 FR-5 |
| AC-6 | Given `skills` is `[]` or absent, when a question arrives, then no routed skill is loaded, the always-loaded ones are, and the router model is not called | PRD-008 FR-7, FR-8 |
| AC-7 | Given N bots and K skills at V20, when V21 runs, then each of the N bots has exactly the K names in `skills`; given a bot with a non-empty `enabled_skills`, or an empty `agent_skills`, V21 aborts and changes nothing | PRD-008 FR-6 |
| AC-8 | Given a bot with `skills`, `admin_users` and `app_id` set, when an admin changes the emoji, turns the animation off and resets it, then after each the three values are identical to before | PRD-008 FR-9, NFR-1 |
| AC-9 | Given a direct write of each wrong shape (an `admin_users` that is not a list of texts, an `app_id` that is a number or empty, a `skills` that is not a list of texts, such as the text `ALL`, a JSON `null`), then the database refuses each and the row is unchanged | PRD-008 FR-10 |
| AC-10 | Given a `skills` of the wrong shape, then the bot reads it as no routed skill, with a warning; given an `app_id` of the wrong shape, then no event reaches the bot and a scheduled job still runs it | PRD-008 FR-11 |
| AC-11 | Given V21 applied, when an operator removes user U from `settings.admin_users`, then U is refused on both the previous and the new image; and an update of the old `admin_users` column is refused by the database | PRD-008 NFR-2 |
| AC-12 | Given V21 applied and the previous image running, when someone mentions a bot, then it is answered | PRD-008 NFR-3 |
| AC-13 | Given any bot, after V21 the `admin_users` and `app_id` in `settings` equal the values the columns held before | PRD-008 NFR-5 |
| AC-14 | Given V22 applied, then `bots` has none of the three columns and a mention is answered | PRD-008 FR-13 |
| AC-15 | Given V21 applied, when a second active bot is given an app id another active bot has, then the database refuses it | PRD-008 FR-14 |

AC-1 to AC-6, AC-8 and AC-10 are run as unit tests of the adapter and the callers; AC-7, AC-9, AC-11, AC-13 to AC-15 need a real Postgres (`tests/migrations/`, `MIGRATION_TEST_DB_URL`, like V19 and V20); AC-12 needs the previous image.

Release checklist (needs a person or another machine):

- [x] Run V21 on a throwaway Postgres, including the generated-column and `jsonb_path_exists` statements: done 2026-12-12 on Postgres 16 (`tests/migrations/test_v21_bots_settings_skills_admins_app.py`, 40 tests). Not run on Supabase.
- [ ] Run V22 the same way when it is written. Owner: not recorded.
- [ ] Confirm `agent_skills` is filled (`make skills-sync` has run) in each environment before V21 reaches it. Owner: whoever deploys the bot.
- [ ] Confirm the Supabase Postgres version supports generated columns and `jsonb_path_exists` in a check constraint (both need version 12 or later). Owner: whoever administers the Supabase project.
- [ ] Time the receiver's lookup by app id before V21 and after the image (NFR-4). Owner: whoever owns the receiver.
- [ ] Follow the updated `/new-bot` text on a test bot and mention it (it answers with the always-loaded skills only), then add a skill to its list and mention it again (PRD-008 FR-12). Owner: not recorded.
- [ ] Confirm that every environment, production included, has V21 applied before its image is rolled out, and merge V22 only after the image runs everywhere. Owner: whoever deploys the bot.

## 9. Risks and open questions

| Item | Type | Owner | Needed by |
|---|---|---|---|
| The SQL of section 4.3 has not been run, and neither has the migration test it needs; generated columns, an immutable helper, `jsonb_path_exists` in a check and a partial unique index on an expression are all untested here | risk | hungnguyen | before review closes |
| Generated columns are a less familiar technique than RFC-008's trigger. If the SQL test shows a problem, the trigger (option B) is the fallback: the rollout and acceptance criteria stand, only V21's last step changes | risk | hungnguyen | the V21 migration test |
| PRD-008 Q3 (refuse a duplicate active app id) is answered yes and is PRD-008 FR-14: the partial unique index, AC-15 | resolved | hungnguyen | done |
| PRD-008 A2 (a missing or unreadable value fails closed: no admins, unreachable, no routed skill) was confirmed by the requester on 2026-12-12; AC-2, AC-6 and AC-10 depend on it | resolved | hungnguyen | done |
| PRD-008 Q6: nothing reports or fixes a skill that is in no bot's list. Without it, adding a skill is a manual step per bot (section 4.3), and forgetting it is silent. A report in `make skills-sync` or a statement run by the DB Migrate workflow would close it, in a later change | open | hungnguyen | before acceptance |
| The skills copied by V21 are those of `agent_skills` at that moment. An environment whose table is behind the files (the sync has not run) gives its bots a shorter list than the files would; V21 aborts only on an empty table | risk | whoever deploys the bot | each environment |
| PRD-008 Q4 (layout) is answered here, in section 5.2: top-level keys. It is the RFC's to decide; reviewers can overrule. Q2 (spelling of `ALL`) is answered by the requester: there is no `ALL`, `skills` is a list | decision | reviewers | before acceptance |
| PRD-008 Q1 is answered by the requester (no bot restricts skills), and V21 verifies it | resolved | hungnguyen | done |
| Between V21 and V22 an empty or absent `skills` means "no routed skill" to the new image and "all" to the previous one | risk (low: an operator must write it in the window) | whoever deploys the bot | each release |
| A whole-document `update ... set settings = ...` erases `admin_users` and `app_id`; it fails closed but takes the bot's admins and its Slack reachability with it | risk | whoever administers the database | the `/new-bot` text |
| V21 takes a short exclusive lock on `bots` while the columns are replaced; requests of the previous image wait for it | risk (low: a few rows) | whoever deploys the bot | each release |
| V22 merged while an older image still runs breaks every request of that image | risk | whoever deploys the bot | before V22 |
| `get_by_id` still decrypts both Vault secrets to read the bot (RFC-007 section 9) | risk (low) | (open) | if it ever matters |

## 10. Decision

- Outcome: Accepted
- Date: 2026-12-12
- Approved by: hungnguyen, 2026-12-12 (PRD-008 approved the same day). No review by the owners of the Supabase project, of the receiver or of the `ansible-infra` rollout is recorded, and no clean-context cold read was done. The acceptance covers the RFC as written, including its answers to the PRD's open points (the unique index on active app ids, the layout of the document, generated columns for the window) and its list of unresolved items in section 9
- Deciders: hungnguyen
- Rationale: option A (generated columns) closes the window in which an admin removed during the rollout could stay an admin, with fewer moving parts than a three-value two-way trigger (section 5.1); one plain list for `skills` and top-level keys keep the document simple (section 5.2)
- Dissent: none recorded
- PRD requirements updated: FR-14 added to PRD-008 (a duplicate active app id is refused), which AC-15 traces to; Q3 and Q4 answered there

## 11. Implementation notes

2026-12-12, V21 and the code (this pull request; V22 is not in it, as section 7 requires):

- Added `src/migrations/V21__bots_settings_skills_admins_app.sql` as designed in section 4.3, with one simplification: the generated `enabled_skills` is `_bots_settings_text_array(settings -> 'skills')` without a `case`, because the helper already returns `{}` for anything that is not an array.
- `BotSettings` gained `skills`, `admin_users` and `app_id`; `BotConfig` lost `enabled_skills`, `admin_users` and `app_id`. `SELECT_BOT` selects `b.id, b.settings` and the two Vault secrets. `get_by_app_id` filters on `b.settings ->> 'app_id'`. The callers changed as in section 4.2 (`agent/agent.py`, `receiver/app.py`, `agent/pr_reminders/service.py`, `agent/skills/loader.py`).
- Deviation from section 4.2: `load_system_prompt` takes `skills` as a **required keyword-only** parameter, not an optional one. An optional parameter would need a default, and the only safe default (empty) means "no routed skill": a caller that forgot it would silently switch every skill off.
- Added tests: the adapter's parsing and fallbacks (`tests/bots/infra/`), the loader (`tests/agent/skills/`), the agent passing the bot's skills (`tests/agent/test_agent.py`), and the receiver ignoring the bot's own app id (`tests/receiver/test_app.py`, which had no test of the event path). The V21 migration tests (AC-7, AC-9, AC-11, AC-13, AC-15, and the aborts of section 4.4) ran against Postgres 16 and passed; two deliberate breakages of V21 (the index's `where active`, the `admin_users` copy) were each caught.
- Documentation updated: `CLAUDE.md`, `.claude/rules/{architecture,database,skills}.md`, `.claude/commands/{new-bot,add-skill}.md`. `/new-bot` registers a bot with `skills: []` and has a step for giving it skills; `/add-skill` has the statement that adds a new skill to the bots' lists.
- Two changes after the pull request's review (2026-12-12), both deviations from sections 4.3, 4.4 and 9:
  - **The generated `enabled_skills` shows an empty or absent `settings.skills` as the one name `(none)`**, which no skill has, instead of `{}`. The previous image reads an empty list as "all skills", so `{}` would have let old workers (during a rolling deploy, or after a rollback) route every skill for a bot whose skills were revoked. With `(none)` that image routes nothing too. This removes the "`skills = []` means different things to the two images" risk of section 9; a list that names skills is read as it is. Tests: `test_the_previous_image_is_never_widened_by_an_empty_or_absent_skills_list`.
  - **The empty-`agent_skills` guard applies only when bots exist.** A fresh database has no bots to give skills to, and its `agent_skills` is filled by the sync that runs after Flyway, so a guard on the table alone made V21 fail there. With bots but no skills it still aborts, and then `make skills-sync` can be run by hand. The "new environment" row of section 4.4 therefore applies to a database that has bots; a fresh one migrates. Test: `test_a_fresh_database_with_no_bots_and_no_skills_yet_migrates`.
- Not done at that point: V22; AC-12 (the previous image against V21) and the rest of the release checklist; the lookup timing (NFR-4); a check on Supabase's Postgres version. The status becomes `Implemented` in the pull request that ships V22.

2026-12-12, V22 (its own pull request, as section 7 requires): `src/migrations/V22__drop_bots_settings_columns.sql` drops the three generated columns and then the helper function `_bots_settings_text_array` (the columns depend on it, so they go first); the unique index on the active app id and the checks on `settings` stay. `tests/migrations/test_v22_drop_bots_settings_columns.py` runs V18 to V22 on Postgres 16 (AC-14: the columns are gone, the document, index and checks remain, and a write to a dropped column fails). **This pull request must be merged only after the image that reads `settings` runs in every environment, production included, for a working day: it is the irreversible point of section 7.** The status is `Implemented` on that assumption; AC-12, the lookup timing (NFR-4) and the Supabase Postgres version check of the release checklist are still to be done by whoever deploys the bot.

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-12 | Status `Implemented`; implementation notes for V22 | V22 drops the three compatibility columns and the helper, as sections 4.3 and 7 planned |
| 2026-12-12 | Implementation notes: `(none)` for an empty skills list in the old column; the empty-skills guard only when bots exist | Pull request review (an automated reviewer): the first was a window in which the previous image widened a bot; the second broke provisioning of a fresh database |
| 2026-12-12 | Implementation notes for V21 and the code; one release-checklist item ticked | Records what was built, the one deviation (required `skills` parameter) and what was run |
| 2026-12-12 | Status `Accepted`; Decision section filled; reviewer and deadline rows updated; AC-15 traces to the new PRD-008 FR-14; two rows of section 9 resolved | Approved by hungnguyen in the session together with PRD-008. No change to the design or to the other criteria. The unrun SQL stays a recorded risk |
| 2026-12-12 | The V21 copy takes every row of `agent_skills`, always-loaded ones included, and aborts only on an empty table; `/new-bot` registers a bot with `skills: []`; PRD-008 A2 resolved. Sections 1, 3, 4.1, 4.3, 7, 8 (AC-7) and 9 changed | The requester's answers to the two questions of the previous change. Still `Draft`, still unrun SQL |
| 2026-12-12 | `skills` is always a list; `ALL` removed. V21 fills it with every routed skill from `agent_skills` and aborts if that table has none; absent and unreadable `skills` mean none; sections 1, 2, 3, 4.1 to 4.4, 5.2, 7, 8 (AC-5, 6, 7, 9, 10) and 9 changed; the sync-after-Flyway ordering added as a failure and a checklist item | PRD-008 changed the same day (D3, Q2, FR-5 to FR-8): the requester decided the setting holds the allowed skills, so a list. The cost, a snapshot that new skills do not join, is recorded as a risk and PRD-008 Q6. Still `Draft`, still unrun SQL |
| 2026-12-12 | First version, `Draft` | Requested by hungnguyen after the requester answered PRD-008 Q1 (no bot restricts its skills). Checked against `bots/core/`, `bots/infra/supabase_bots.py`, `receiver/app.py`, `agent/agent.py`, `agent/skills/{loader,router}.py`, `agent/pr_reminders/service.py`, V1, V13, V19, V20 and RFC-008. The RFC checklist was applied by the author; no cold read by a clean-context reader has been done, and the SQL has not been run |
