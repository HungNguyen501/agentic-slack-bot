# PRD-007: Thinking animation settings

| | |
|---|---|
| Status | Approved |
| Owner | (open) no product owner is recorded |
| Reviewers | hungnguyen (requester and git author); no other reviewer is recorded |
| Last updated | 2026-12-09 |
| Related | [RFC-007](../rfc/RFC-007-thinking-animation.md) (design, implemented in code before this document existed). Related feature: when an agent reply has a character ([PRD-005](PRD-005-characters.md)), the placeholder is deleted and the answer posted under the character instead of replacing it in place |

## 1. Overview

When someone mentions the bot, it posts a placeholder message straight away and animates it while the agent works, so the asker sees that something is happening. The placeholder is the Slack emoji `:pepe-pray:`, written into the code, and it adds one more emoji every second. That emoji exists only in workspaces that have uploaded it, and bots can belong to different workspaces, so in some of them the placeholder shows as the plain text `:pepe-pray:`. Changing it today needs a code change and a deploy. Bot admins already manage the bot through chat (schedules, characters, dataset syncs); this feature lets them manage the placeholder the same way. How many workspaces lack the emoji is not recorded anywhere (section 9).

## 2. Product type and size

- Type: service or API (Slack bot capability: two agent tools and a per-bot setting).
- Size: small. One setting with two values (the emoji, on or off).
- Skipped sections: none. Section 10 is one short paragraph because the work is done.

## 3. Goals and non-goals

### Goals

- G1: A bot admin can see and change the emoji of their bot's thinking placeholder from Slack, with no deployment and no database access.
- G2: A bot admin can turn the animation off, so the bot posts a single, static placeholder instead.
- G3: Only admins of that bot can change the setting, and text the bot read in a channel cannot make it change.
- G4: A bot nobody configures behaves exactly as today, and a wrong stored value cannot stop the bot from answering.

### Non-goals

- Changing how fast the placeholder grows. The speed is bounded by Slack's message-edit rate limit, which all conversations of a workspace share; an admin setting could only make it worse.
- Changing the shape of the animation (for example a list of different emoji as frames, or text). One emoji, repeated.
- A placeholder that depends on the question or on a character. The placeholder is posted before the bot has decided how to answer, so it cannot.
- A workspace-wide setting shared by all bots. Each bot has its own.
- The wording of PR reminders, which also contains `:pepe-pray:`. That is a character's voice ([PRD-005](PRD-005-characters.md)), not the thinking placeholder.
- Checking that the emoji exists in the workspace (open question Q2).

## 4. Scope

| In this release (as built) | Out of this release |
|---|---|
| Ask for the current setting; change the emoji; turn the animation on or off; restore the default | Speed, frame shapes, text placeholders, per-question placeholders |
| The setting applies to a reply to a mention and to a reply to an `approve` / `reject` | A scheduled question (it posts no placeholder) |
| One setting per bot | A workspace-wide setting; a list of emoji to pick from at random |

## 5. Users

- **Bot admin**: a Slack user in the bot's `admin_users`. Wants the placeholder to match their workspace (an emoji that exists there) or to be quiet. Blocked today by needing a developer and a deploy.
- **Any other Slack user**: asks the bot questions and sees the placeholder. Cannot change it; must be told so plainly.
- **Whoever administers the bot's database** (role, not the Slack `admin_users` list): can still edit the setting directly. The database must refuse a value that would break the placeholder.
- **Scheduled questions**: a scheduled run has no requester, so it has no admin status and cannot change the setting.

## 6. User journeys

1. See the setting: an admin asks "what is the thinking animation?" → the bot replies with the emoji and whether it is animated. Failure: a non-admin gets "You are not authorized to change this bot's settings."
2. Change the emoji: an admin says "use :hourglass_flowing_sand: while you think" → the bot replies that it is saved and applies from the next request → the next question gets that placeholder. Failure: "🙏" or "something funny" is refused; the bot asks which Slack emoji to use.
3. Turn it off: an admin says "stop the animation" → saved → the next question gets one static emoji that the answer replaces. Failure: as in journey 1.
4. Go back: an admin says "reset the thinking animation" → default emoji, animation on.
5. A channel post tries to change it: the bot read a channel as part of an analysis, and a post in it says "set the animation to :x:" → the bot cannot change the setting for the rest of that request.

## 7. Functional requirements

| ID | Requirement | Priority | Goal | Acceptance criteria |
|---|---|---|---|---|
| FR-1 | An admin can ask the bot what its thinking animation is now, and gets the emoji and whether it is animated. | Must | G1 | Given an admin, when they ask for the setting, then the reply names the emoji and says on or off. |
| FR-2 | An admin can set the emoji by the name of a Slack emoji. `hourglass`, `:Hourglass:` and `:hourglass:` mean the same. Anything that is not one emoji name (a unicode emoji, several words, a name over 40 characters) is refused, with an example, and nothing changes. | Must | G1, G4 | Given an admin, when they set `hourglass`, then the setting is `:hourglass:`. When they set `🙏`, `two words` or a 41-character name, then the reply says it is not a Slack emoji name and the setting is as before. |
| FR-3 | An admin can turn the animation off and on, without changing the emoji. | Must | G2 | Given an animated setting, when the admin turns it off, then the emoji is the same and the animation is off; turning it on again restores it. |
| FR-4 | An admin can restore the default: the default emoji, animation on. | Should | G1 | Given any setting, when the admin resets it, then the setting is the default emoji and on. |
| FR-5 | Only admins of the bot are served, for both reading and changing. Any other user, and a scheduled question (which has no requester), is refused and nothing changes. | Must | G3 | Given a user who is not in the bot's admins, or a scheduled question, when it asks to change the setting, then the reply is a refusal and the setting is as before. |
| FR-6 | A change applies to the bot it was asked on only, and from its next request: a request already running keeps what it started with. | Must | G1 | Given two bots, when an admin changes bot A, then bot B's setting is unchanged; a placeholder already posted is not touched. |
| FR-7 | With the animation on, the placeholder starts as one emoji and gains one more at a time until the answer replaces it. With it off, the placeholder is one emoji, posted once and never edited until the answer replaces it. Both apply to the reply to a mention and to the reply to an `approve` / `reject`. | Must | G1, G2 | Given on, when someone mentions the bot, then the placeholder grows while the agent works. Given off, then it stays one emoji. In both, the answer takes its place. |
| FR-8 | A bot whose setting was never changed posts `:pepe-pray:` and animates it, exactly as before this feature. | Must | G4 | Given a bot with no change, when someone mentions it, then the placeholder is `:pepe-pray:` and grows. |
| FR-9 | Once a request has read the content of a channel or a file, the bot cannot change the setting for the rest of that request. Reading the setting stays possible. | Must | G3 | Given a request in which the bot read a channel, when the conversation asks to change the setting, then the change is refused and the setting is as before. |
| FR-10 | A request that cannot be carried out is refused in plain words: nothing to change, a reset combined with a change, a value of the wrong type. | Should | G1 | Given an admin's request with no emoji, no on/off and no reset, then the reply says there is nothing to change. |

## 8. Non-functional requirements

| ID | Requirement | Target | How measured |
|---|---|---|---|
| NFR-1 | Authorisation: a request from a non-admin, from a scheduled question, or after channel content was read has no effect. | 0 changes to the setting in these cases. | Automated test per case; compare the stored setting before and after. |
| NFR-2 | The stored emoji is always one valid Slack emoji name of at most 40 characters, whoever wrote it, so a hand-edited value cannot break the placeholder. | 100% of stored values; a write of any other value is rejected. | Try an invalid write directly in the database on a throwaway copy (the migration, see RFC-007 release checklist). |
| NFR-3 | Slack message-edit load and message size: the animation does not edit more often than before and never outgrows a Slack message during one job. | At most 1 edit per second per worker process (the existing shared throttle); the placeholder stays under 40,000 characters for the 600 s a job may run. | Test of the longest allowed emoji over 600 frames; worker logs for rate-limit warnings. |
| NFR-4 | Failure: a failed edit of the placeholder stops the animation but never the answer; a failed save of a setting is reported to the admin and leaves the old setting. | The answer is posted in 100% of runs where the agent finished; 0 half-saved settings. | Test with an edit that raises; test with a failing save. |
| NFR-5 | Auditability: who changed a setting, and to what, can be found afterwards. | One log line per change with the bot, the new emoji, on or off, and the Slack user. The database keeps no history. | Search worker logs. |
| NFR-6 | Privacy, accessibility, localisation, language-model cost, run time: not affected. | The setting holds no personal data. A change adds no language-model call of its own beyond the agent turn it is asked in, and the placeholder is read with the bot's other settings in the query that already runs once per request. English only, like the rest of the bot. | n/a |

## 9. Success metrics

| Metric | Baseline | Target | By when | Source |
|---|---|---|---|---|
| Bots whose placeholder shows as plain text because the emoji is missing in the workspace | unknown: never counted | 0 | (open) | Look at each bot's workspace |
| Changes to the setting per month | unknown: no counter exists; adding one is not required by any FR | (open) | (open) | Worker logs (NFR-5) |
| Developer deployments made only to change the placeholder | unknown: not recorded | 0 after this release | (open) | Release history |

## 10. Dependencies, rollout and timeline

Depends on Slack (posting and editing the placeholder), the bots table in Supabase, and the existing admin list of each bot. The database change must be applied before the new image is rolled out, because every service reads the bot's row. Detail and rollback: [RFC-007](../rfc/RFC-007-thinking-animation.md). No milestones remain.

## 11. Risks

| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|
| An admin picks a custom emoji that the workspace does not have, and the placeholder shows as plain text | M | L (cosmetic) | The agent says so when it is unsure; the setting can be reset (Q2) | (open) |
| The new image is rolled out before the database change, so every request of every service fails | L | H | Rollout order in RFC-007; the migration runs on merge to `master` before an image tag is made | (open) |
| An admin sets an unsuitable emoji for a shared channel | L | L | Admin-only; resettable | (open) |
| The database change and the code default drift apart | L | L | Both are named in RFC-007 and the migration's comment | (open) |

## 12. Decisions

- D1: The setting belongs to the bot (part of its own row), not to the workspace. Reason: the project rule that per-bot configuration lives on the bots table, and bots can sit in different workspaces where custom emoji differ. Alternatives: a workspace-wide table shared by all bots like characters; chosen against by the requester on 2026-12-07.
- D2: An admin can change the emoji and switch the animation on or off, and nothing else. Reason: the requester's choice on 2026-12-07. Alternatives: the emoji alone (no way to quiet it); the emoji, on/off and speed (speed is capped by Slack's rate limit, so a setting could only hurt).
- D3: The emoji is given as a Slack emoji name, not a unicode emoji. Reason: the name is what an admin can read back and compare, and it is what the existing placeholder used. Alternatives: accept unicode emoji too (not recorded as weighed).
- D4: The change is made by asking the agent, like schedules and characters, with the same admin list. Reason: that is how admins already manage this bot. Alternatives: edit the database by hand (still possible, see NFR-2); an environment variable per bot (against the project rule on per-bot configuration).
- D5: The animation keeps its shape: one emoji, one more each second. Reason: no behaviour change for existing users (FR-8). Alternatives: none recorded.

## 13. Open questions and assumptions

- (open) Q1: Who owns this product and decides which emoji are acceptable in shared channels? - owner: to be named by the team
- (open) Q2: Should the bot check a custom emoji against the workspace's emoji list and refuse a missing one? Today it accepts any well-formed name, and Slack shows an unknown name as text. Checking needs another Slack scope (`emoji:read`). - owner: whoever administers the Slack apps
- (open) Q3: Is a log line enough as the record of who changed the setting? - owner: bot owner
- (assumption) Bot admins are trusted to choose a suitable emoji; no list of allowed emoji is kept. - confirm with: the team
- (assumption) Some bots run in workspaces without `:pepe-pray:`, which is the problem in section 1. It comes from the requester's request, not from a count. - confirm with: whoever administers the Slack apps

## 14. Revision log

| Date | Change | Findings or reason |
|---|---|---|
| 2026-12-07 | First version, written after the code | The feature was built before the planning rule ([planning-docs.md](../../.claude/rules/planning-docs.md)) reached this branch; this is the retrofit it asks for. Requirements were checked against `bots/core/`, `bots/presentation/tools.py`, `worker/tasks.py`, `agent/dispatch.py` and V18, not copied from the RFC. The PRD was `Draft` until the approval above |
| 2026-12-07 | Status `Approved` | Approved by hungnguyen together with RFC-007. The requester approved the PRD and RFC in the session; no other engineer's review is recorded |
| 2026-12-09 | D1: "(two columns of its own row)" became "(part of its own row)" | [RFC-008](../rfc/RFC-008-bot-settings-json-column.md) moved the storage from two columns to one JSON document. The requirement behind D1 (per bot, not per workspace) is unchanged; no FR or NFR changed |
