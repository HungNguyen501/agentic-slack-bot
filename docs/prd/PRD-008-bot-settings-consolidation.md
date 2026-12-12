# PRD-008: Bot skills, admins and Slack app id in the settings document

| | |
|---|---|
| Status | Approved |
| Owner | (open) no product owner is recorded |
| Reviewers | hungnguyen (requester and git author), who approved it on 2026-12-12 together with RFC-009. No other engineer's review is recorded |
| Last updated | 2026-12-12 |
| Related | [PRD-007](PRD-007-thinking-animation.md) and [RFC-008](../rfc/RFC-008-bot-settings-json-column.md) (the `settings` document this builds on). The RFC that satisfies it: [RFC-009](../rfc/RFC-009-bot-settings-consolidation.md) (`Accepted`) |

## 1. Overview

A bot's configuration is split over two places in its `bots` row: the `settings` document (thinking animation, since RFC-008) and three separate columns: `enabled_skills` (which skills the bot may use), `admin_users` (who may manage it) and `app_id` (which Slack app it is). Whoever registers or edits a bot must know which setting lives where, and each new per-bot setting has to choose between a column and a key. The requester wants all of it in `settings`, and wants two small changes on the way: `enabled_skills` is renamed `skills`, and it holds the list of skills the bot may use, so every existing bot gets the list of all skills. The reason for the move is not written down by the requester; section 13 records it as an assumption. Users of the bot should notice nothing on the day: today's empty list, which means no restriction, becomes the explicit list of every skill. What changes for operators is that a skill added later is not available to a bot until it is in that bot's list (section 11).

## 2. Product type and size

- Type: service or API (Slack bot; a change to how per-bot configuration is stored and read).
- Size: small. Three values move; one is renamed and becomes an explicit list.
- Skipped sections: none. Sections 9 and 10 are short because there is no user-facing launch.

## 3. Goals and non-goals

### Goals

- G1: Everything configured per bot (except its identity `id`, its `active` flag and its Slack credentials, which stay as they are) is read from one place, the `settings` document.
- G2: No bot changes behaviour: the same people are admins, the same Slack app reaches the same bot, and the same skills are available. The only difference is how "all skills" is stored: as the list of them.
- G3: A bot's skills setting says what it means: the list of the skills it may use. An empty or missing value is not a way of saying "all".
- G4: Moving the values does not open a hole: nobody gains admin rights, loses the removal of an admin, or reaches a bot they could not reach before, during the rollout or after it.

### Non-goals

- A way for an admin to read or change `skills`, `admin_users` or `app_id` by asking the agent. Admin rights and a bot's identity are changed in the database only, as today. Adding that is a new requirement in a later PRD, not a side effect of this one.
- Moving the bot's token and signing secret references, `id` or `active`. They are the bot's identity and credentials, not settings an admin sets.
- Checking that a skill name in the list exists. A name that matches no skill is ignored today and stays ignored.
- Per-user or per-channel skill access.
- Adding a newly synced skill to the bots' lists automatically (open question Q6). Until then an operator does it.
- Changing what `skills` gates: it restricts the skills the router may pick; the always-loaded skills (`core`, `filters`, `formatting`) are loaded for every bot.

## 4. Scope

| In this release | Out of this release |
|---|---|
| `skills`, `admin_users` and `app_id` stored in `settings` and read from there | Agent tools to manage them (non-goal above) |
| `enabled_skills` renamed `skills`; every existing bot gets the list of all skills; a new bot starts with an empty list | Moving `id`, `active`, the token and signing-secret references |
| Documented way to register a bot writes the new shape | Per-user or per-channel skill rules |
| Removing the three old places once nothing reads them | Validating skill names against the skills table |

## 5. Users

- **Bot operator**: whoever registers a bot or edits its row in Supabase (the `/new-bot` checklist today). Wants one place to look and one shape to write. Blocked today by three columns plus a document.
- **Bot admin**: a Slack user in the bot's admin list. Wants to keep exactly the rights they have, no more and no fewer.
- **Any other Slack user**: asks the bot questions; wants the same answers and the same refusals.
- **The receiver, worker and scheduler** (systems, not people): every request resolves the bot from its row, so a change in how the row is read affects all three. The receiver resolves the bot from the Slack app id of each event.

## 6. User journeys

1. A message reaches the bot: Slack posts an event with the app id of the bot's app → the receiver finds the active bot with that app id → the request is answered as before. Failure: an app id that no active bot has is refused, as today.
2. An admin manages schedules: the admin asks the bot to list schedules → the bot checks the admin list → answers. Failure: a user not in the list is refused, as today.
3. The bot ignores itself: a message posted by the bot's own Slack app (its replies, its reminders) arrives or is found in a channel scan → it is skipped, as today.
4. A question that needs a skill: the router picks among the skills the bot may use → only those in the bot's list (the always-loaded ones are loaded regardless).
5. An operator registers a new bot: follows the checklist, which starts the bot with no routed skills, then adds the skills it should use → the bot answers its first question. Failure: a value of the wrong shape is rejected when it is written, not discovered when the first message arrives.
6. The rollout: the old and the new image both run for a while; admins are added or removed by an operator in that time. Failure to avoid: the old image and the new one disagree about who is an admin.
7. An operator adds a skill: a new skill file is merged and synced → the operator adds its name to the lists of the bots that should use it → the router can pick it for them. Failure: the operator does not, and no bot ever uses the skill; nothing says so (risk in section 11, Q6).

## 7. Functional requirements

| ID | Requirement | Priority | Goal | Acceptance criteria |
|---|---|---|---|---|
| FR-1 | A bot's admin list is read from `settings`. The people who were in a bot's `admin_users` before the change are its admins after it, and no one else is. | Must | G1, G2 | Given a bot with admins A and B before the change, when A and a non-admin C each ask for a schedule list, then A is served and C is refused; B is served too. |
| FR-2 | A bot with no admin list set has no admins: every admin-only tool is refused for everyone. | Must | G2, G4 | Given a bot whose settings hold no admin list, when anyone asks for an admin-only tool, then the reply refuses. |
| FR-3 | The Slack app that reaches a bot is read from `settings`. An event carrying a bot's app id reaches that bot, as before. An event whose app id matches no active bot is refused as before. | Must | G1, G2 | Given bots X and Y with different app ids, when an event with X's app id arrives, then the reply comes from X; with an unknown app id the receiver answers with its existing "no active bot" refusal; with the app id of an inactive bot, the same refusal. |
| FR-4 | Messages posted by the bot's own Slack app are still ignored: its own events at the receiver, and its own messages when a PR reminder scans a channel. | Must | G2 | Given a message with the bot's app id, when it arrives as an event or is found in a channel scan, then it starts no job and does not keep a PR in the reminder window. |
| FR-5 | A bot's skills are one setting named `skills`: a list of skill names. The router may pick only the routed skills in that list. The always-loaded skills are loaded for every bot, whatever the list says. | Must | G3 | Given a list that holds `billing`, when a question fits the `billing` skill, then it may be picked; given a list without `billing`, then it is not, and the always-loaded skills are still in the prompt. |
| FR-6 | Every bot that exists when the change ships has `skills` set to the names of every skill that exists then (every row of the skills table; the always-loaded ones are inert in the list, since they load for every bot). | Must | G2, G3 | Given N bots and K skills before the change, when it has shipped, then each of the N bots has exactly those K names in `skills`, and the router can pick any routed one of them for each bot. |
| FR-7 | A bot whose settings hold no `skills` has an empty list (FR-8): it gets no routed skill. A newly registered bot starts with an empty list, and an operator adds the skills it should use. | Must | G3 | Given a bot registered with no `skills`, when a question arrives, then no routed skill is loaded. (Assumption A2.) |
| FR-8 | A bot that has a list of skills where the list is empty gets only the always-loaded skills, no routed skill. This replaces today's "empty means all". | Must | G3 | Given `skills = []`, when a question fits `billing`, then `billing` is not loaded; the always-loaded skills are. |
| FR-9 | Changing the thinking animation through the agent (a change or a reset) leaves `skills`, the admin list and the app id as they were. | Must | G4 | Given a bot with all three set, when an admin changes the emoji, turns the animation off and resets it, then after each the three values are identical to before. |
| FR-10 | A value of the wrong shape cannot be stored: an admin list that is not a list of texts, an app id that is not text, `skills` that is not a list of texts (the text `ALL` is refused too). The database refuses the write. | Must | G4 | Given a direct write of each wrong shape, then each is refused and the row is unchanged. |
| FR-11 | A wrong value that is already stored (written around the check) never makes the bot answer more than it should or stop answering: an unreadable admin list means no admins; an unreadable app id means the bot cannot be reached from Slack; an unreadable `skills` is read as an empty list (no routed skill) with a warning that names the bot and the key. | Must | G4 | Given each unreadable value, then the request is answered or refused as stated, and the warning is logged. (Assumption A2.) |
| FR-12 | The documented way to register a bot (the `/new-bot` checklist) registers the new bot with an empty `skills` list, shows how to add skills, and writes its admins and app id in the new shape; the instructions for adding a skill tell the operator to add its name to the lists of the bots that should use it, with the statement to do it. | Should | G1, G3 | Given a bot registered by following the checklist, when it is mentioned in a channel, then it answers with only the always-loaded skills; given a skill added to its list by following the instructions, then a question that fits that skill gets it. |
| FR-13 | When the change is complete, the columns `enabled_skills`, `admin_users` and `app_id` no longer exist, and nothing reads them. | Must | G1 | Given the final step applied, then the bots table has none of the three columns and a mention is answered. |
| FR-14 | Two active bots cannot have the same Slack app id: the database refuses the write. An inactive bot may share one. | Should | G4 | Given an active bot with app id X, when a second active bot is given X, then the write is refused and the first bot's row is unchanged; given the first bot inactive, then it is accepted. |

## 8. Non-functional requirements

| ID | Requirement | Target | How measured |
|---|---|---|---|
| NFR-1 | Authorisation: no agent tool, and nothing the bot has read in a channel, can change a bot's admin list, `skills` or app id. | 0 tool paths write these keys. | Review of the tool schemas against the write path; a test that every settings-changing tool leaves the three untouched (FR-9). |
| NFR-2 | No lost revocation: an admin removed by an operator at any time during the rollout is not an admin after it, and an admin added is one. | 0 differences between the admin list an operator last wrote and the one the running code reads, at each step of the rollout. | Compare the list in the row with what an admin-only tool accepts, with the old image and with the new one, at each step (RFC rollout checklist). |
| NFR-3 | No failed requests from the rollout: the old image keeps working until the last of its instances is replaced. | 0 failed bot lookups attributable to the migration, in receiver, worker and scheduler. | Error logs of the three services during the rollout. |
| NFR-4 | Bot lookup time: the receiver's lookup of a bot from an app id is no slower than today, because Slack expects an acknowledgement within 3 seconds and every event does this lookup. | Not more than today's p95 plus 5 ms at the current number of bots. (Assumption A3: the 5 ms and that the current baseline is unmeasured.) | Time the lookup before and after on the same data (RFC rollout checklist). |
| NFR-5 | Data safety: nothing is lost in the move. Before the old columns go, the settings hold every value the columns held. | 100% of bots: admin list, app id equal to the old columns (`skills` equals the skill names, per FR-6). | A query comparing the two for every bot, run before the final step. |
| NFR-6 | Privacy, availability beyond NFR-3, cost, language-model use, accessibility: not affected. | The values move between two places in the same table: Slack user ids and an app id, already stored there; no new data, no new call. | n/a |

## 9. Success metrics

| Metric | Baseline | Target | By when | Source |
|---|---|---|---|---|
| Places where a bot's configuration is stored | 4 (the `settings` document and the three columns) | 1 (the document) beside `id`, `active` and the credential references | (open) | Bots table definition |
| Bots whose behaviour differs after the change (admins, app id, skills available) | unknown: no comparison exists; the check in NFR-5 and the Q1 query produce it | 0 | The release of the final step | The comparison query of NFR-5, and a test per bot of FR-1 and FR-3 |
| Bots that today restrict their skills with a list | 0 per the requester (Q1), not verified by a query | confirmed by the migration's own check | (open) | `select id, enabled_skills from bots where cardinality(enabled_skills) > 0` |

## 10. Dependencies, rollout and timeline

Depends on the `settings` document and its checks ([RFC-008](../rfc/RFC-008-bot-settings-json-column.md)), the skills table (the router reads skill names from it), the receiver, worker and scheduler (all three read the bot's row) and the `ansible-infra` rollout. The old image reads the three columns, so the new values must exist before the new image runs and the columns must go only after the old image is gone, as RFC-008 did for the thinking columns; the order and the rollback belong to the RFC. Nothing for users to learn: no announcement, no training.

## 11. Risks

| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|
| A bot that restricts its skills today is given every skill by FR-6 and can now use skills its operator had hidden | L (the requester says none does, Q1) | M | The migration aborts if a bot has a list, so it cannot widen one silently | hungnguyen |
| An admin is removed in the old column after the copy and before the new image runs, and stays an admin | M (a window of a rollout) | H (a revoked person keeps admin rights) | NFR-2; the RFC must close the window (RFC-008 did it with a trigger) | (open) |
| `app_id` has no uniqueness rule today (the lookup takes the first match). Moving it keeps that, or a new rule fails the migration if two active bots share one | L | M | FR-14; the migration aborts, changing nothing, if two active bots share one today | hungnguyen |
| The settings document is rewritten by the thinking-animation update; a defect there could erase the admin list, which makes every admin tool refuse (fail closed), or the app id, which makes the bot unreachable | L | H | FR-9, NFR-1 | (open) |
| The document's rule "an absent key means the default" does not fit `app_id` (there is no default app id) | H | L | FR-11 states what absent means for each of the three | (open) |
| Lookup by app id gets slower | L | M | NFR-4 | (open) |
| A skill added later is in no bot's list, so no bot ever uses it, and nothing reports it. Today a bot with no restriction gets every new skill without anyone doing anything | H (every new skill) | M | FR-12 (instructions and statement); Q6 | (open) |
| A new environment: the migration copies the skills present in the skills table, which is filled by the sync that runs after the migration, so the bots could get an empty list | L | M | The RFC makes the migration abort when the table is empty | (open) |

## 12. Decisions

- D1: The three values move into `settings`. Reason: the requester's choice on 2026-12-12; the likely reason is in A4. Alternatives: leave them as columns (status quo); move only `skills`. The requester did not record which were weighed.
- D2: `enabled_skills` is renamed `skills`. Reason: the requester's choice on 2026-12-12 ("renamed to skills"). Alternatives: not recorded.
- D3: `skills` is always a list of skill names, and every existing bot is given the names of all skills (the always-loaded ones too, which are inert in the list), written explicitly, and a new bot starts with an empty list (confirmed by the requester on 2026-12-12). Reason: the requester's choice on 2026-12-12: the setting holds the skills a bot may use, so it is a list (the first request, a value `ALL` for every bot, was replaced the same day). Alternatives: the value `ALL` as a shorthand next to lists, which follows every new skill automatically and needs two kinds of value (the earlier draft); no value at all for existing bots. The cost of the chosen one is that the list is a snapshot: see the risk in section 11 and Q6.
- D4: Admin rights and the app id are not changeable through the agent (non-goal, section 3). Reason: they decide who may use the bot and which bot a Slack app reaches; nothing in the request asks for it. Alternatives: an admin-only tool, as for the thinking animation (a possible later PRD).

## 13. Open questions and assumptions

- (answered 2026-12-12) Q1: Does any bot have a non-empty `enabled_skills` today? Answer from hungnguyen: no bot restricts its skills, so FR-6 widens nothing. Not verified by a query; [RFC-009](../rfc/RFC-009-bot-settings-consolidation.md) makes the migration check it and abort if one does
- (answered 2026-12-12) Q2: How is `ALL` spelled in the document? Answer from hungnguyen: it is not; `skills` is a list, and existing bots get the names of all skills (D3)
- (answered 2026-12-12) Q3: Should two active bots with the same app id be refused by the database from now on? Yes: hungnguyen approved the PRD together with RFC-009, which proposes it; it is FR-14. The migration refuses to run if two active bots share an app id today, so the data is checked by the migration
- (answered 2026-12-12) Q4: The layout inside the document: top-level keys (`skills`, `admin_users`, `app_id`) or one object per feature as [RFC-008](../rfc/RFC-008-bot-settings-json-column.md) does for `thinking`. - owner: RFC author
- (open) Q5: Who owns the bot registry and decides who may be an admin? - owner: to be named by the team
- (open) Q6: Should `make skills-sync` (or the DB Migrate job) report the bots whose `skills` lack a skill that was just synced, or add it to them, so a new skill is not silently unused? It is not required here; without it FR-12 is a human step. - owner: hungnguyen, needed by: before the RFC is accepted
- (resolved) A1: `skills = []` means no routed skills. It follows from `skills` being a list of what the bot may use (D3), so it is no longer an assumption
- (confirmed 2026-12-12) A2: A missing or unreadable value falls back as FR-7 and FR-11 state (admins: none, app id: unreachable, skills: none). All three fail closed, as a list of what is allowed that cannot be read allows nothing. The cost for `skills` is that the bot answers with only the always-loaded skills and a warning in the log, not that it stops. Confirmed by hungnguyen
- (assumption) A3: The 5 ms margin in NFR-4 is a proposal; the baseline lookup time was not measured. Confirm with: whoever owns the receiver
- (assumption) A4: The reason for the move is the one RFC-008 gave for the thinking animation: one place for every per-bot setting, so the next one is a key and not a column. The requester did not say it for these three. Confirm with: hungnguyen

## 14. Revision log

| Date | Change | Findings or reason |
|---|---|---|
| 2026-12-12 | Status `Approved`. FR-14 added (a duplicate active app id is refused); Q3 and Q4 answered; the risk row on `app_id` and `Related` follow | Approved by hungnguyen in the session, together with RFC-009. FR-14 is the requirement behind the unique index that the RFC proposed (it is new, so it takes a new number, and the RFC's AC-15 now traces to it). Q4 is decided by RFC-009 section 5.2. Open after approval: Q5 (owner), Q6 (reporting a skill no bot lists), assumptions A3 and A4. No other engineer's review is recorded |
| 2026-12-12 | Backfill gives every skill, always-loaded ones included; a new bot starts with an empty list; A2 confirmed. Changed scope, journey 5, FR-6, FR-7, FR-12, NFR-5, two risk rows, D3, A2 | The requester's answers to the two questions of the previous change. No ID renumbered or removed; still `Draft` |
| 2026-12-12 | `ALL` removed: `skills` is a list, existing bots get all routed skills. Changed G2, G3, scope, journeys 4, 5 and a new 7, FR-5 to FR-8 (A1 resolved), FR-10 to FR-12, NFR-5, two risk rows, D3, Q2 answered, A2, new Q6 and a non-goal | The requester's change of mind: the setting should hold the allowed skills, so a list. It makes a skill added later invisible to bots until listed (new risk, Q6). No ID renumbered or removed. Status stays `Draft` |
| 2026-12-12 | Q1 answered; the risk row, the metric row and `Related` updated for it and for RFC-009 | The requester said no bot restricts its skills. Status stays `Draft`: the requirements did not change |
| 2026-12-12 | First version, `Draft` | Requested by hungnguyen: move `enabled_skills`, `admin_users` and `app_id` into `settings`; rename `enabled_skills` to `skills`; give existing bots `ALL`. Checked against `bots/core/`, `bots/infra/supabase_bots.py`, `receiver/app.py`, `agent/skills/loader.py`, `agent/pr_reminders/`, V1 and RFC-008. The PRD checklist was applied by the author (no cold read) |
