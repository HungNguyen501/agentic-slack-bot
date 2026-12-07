# PRD-005: Characters

*Give the bot's PR reminders and agent replies a voice, chosen per thread, managed by admins without a deploy*

| | |
|---|---|
| Status | Approved |
| Owner | hung@100xteam.ai (author of the existing design document; the product owner is not recorded, confirm) |
| Reviewers | n/a, written after the feature was built (retrofit); reviewers are not recorded |
| Last updated | 2026-12-07 |
| Related | RFC: [RFC-005](../rfc/RFC-005-characters.md). Prior PRD: PRD-004 (PR review reminders, [PRD-004-pr-review-reminders.md](PRD-004-pr-review-reminders.md)), whose reminder messages this feature gives a voice |

## 1. Overview

The bot speaks in one fixed voice. PR reminders post the same built-in English wording in every channel, and the only variety is a header that rotates every 30 minutes (`ReminderMessages.HEADER_ROTATION_SECONDS`). A recurring reminder can repeat as often as every 30 minutes (`PR_REMINDER_MIN_INTERVAL_MINUTES`). Agent replies have one tone, the one in the agent's skill files. The people who read these messages are Slack users in engineering channels, and the admins who run the bot have no way to give a feature or a task area its own tone without changing code and deploying.

This PRD describes characters: named voices with a sender name and icon that a bot admin can add, change, switch off and remove by chatting with the bot. A thread keeps one character. A character changes how the bot sounds and never what it says: facts, SQL, numbers, links and permissions stay as they are, and reminders remain fixed-template messages written by code, not by a model.

The reason to do it is the one the original design gives: repeated reminders read as the same message every time (this is the author's reading, not a measured fact, see section 13). The PRD records what the shipped behaviour is and what it must keep guaranteeing.

## 2. Product type and size

- Type: service or API (Slack bot; agent tools, background jobs and a Slack sender identity)
- Size: medium (two kinds of output voiced, an admin surface, a seeded starter cast and several safety guarantees)
- Skipped sections: none. Parts reduced: section 9 (no metric has a baseline or a source), section 10 (no dates are recorded; one line), NFR rows for privacy, accessibility, localisation and job duration state "not affected" with a reason.

## 3. Goals and non-goals

### Goals

- G1: PR reminders and agent replies can sound different from the built-in voice, with a distinct sender name and icon, and a thread keeps one voice.
- G2: A voice never changes the facts of a message: SQL, identifiers, numbers, links, tool arguments and who may do what stay exact, and the only people a reminder can mention are the validated users named in the request.
- G3: Bot admins can see, add, change, switch off and remove characters, and change what each speaks for, by asking the bot, without a deploy.
- G4: A missing, switched-off, invalid or unreadable character never stops a reminder or a reply: the bot falls back to its built-in voice.
- G5: A starter cast exists from the first deploy, without overwriting anything an admin changed later.

### Non-goals

- Pinning a feature or a thread to one specific character. A character is picked at random from those that apply.
- A cast per bot. Characters are shared by every bot in the workspace, like skills and synced datasets.
- Renaming a character. A rename is a remove and an add.
- Voicing the reviewer replies (`approve <id>`, `reject <id>`) and the fixed refusal and error texts. They keep their fixed wording.
- Letting a model write or rewrite a reminder in a character's voice. Reminder text stays deterministic.
- Tying a character to a tool name. A voice applies to a task area or to a feature, not to a tool.
- Recording any song, artist or lyrics: the five starter characters are named after Vietnamese songs only as a naming choice.

## 4. Scope

| In this release | Out of this release |
|---|---|
| A character's sender name and icon on the messages it speaks | Voice for reviewer approve and reject replies; a feature target for them can be added later |
| Voice for PR reminders (header, subject wording, age quips, author lines, footer, expiry and unreadable-channel notes) | Voice for other code-posted messages, such as a dataset sync failure note (revisited when a feature needs it) |
| Voice for agent replies, chosen from the task areas the question was routed to, and for scheduled-question summaries and answers | Per-bot characters (not requested) |
| One character per thread | Pinning a character to a thread or a feature |
| Admin tools to list, add, change (including what a character speaks for), switch off and remove characters, with a check-before-store step | A way to rename a character |
| Five starter characters shipped with the bot | Any character bound by default to the core task area: none of the five is, so other tasks keep the plain voice until an admin binds one |

## 5. Users

- **Any Slack user** (the people in a channel where the bot posts): reads PR reminders in PR threads and agent replies. Today every message sounds the same. They never configure anything.
- **Bot admin** (a user listed as an admin of the bot): chooses the voices. Today the wording is fixed in code, so any change needs a deploy. Admins already manage schedules and dataset syncs through the bot, and manage characters the same way.
- **Workspace operator** (whoever owns the bot's Slack app and its database): grants the Slack permission that lets a message carry a custom sender name and icon, and holds write access to the stored characters. Write access decides what the bot posts in channels, so it is as sensitive as write access to the agent's skills.

## 6. User journeys

1. A reminder in a PR thread: a scheduled or one-off PR check finds a PR waiting for review → the bot posts in the PR's thread, under a character's name and icon, in that character's wording, mentioning the people the requester named → later reminders in that thread use the same character. Failure: the stored characters cannot be read, so the reminder still posts, in the built-in voice and under the bot's own name.
2. A question to the bot: a user asks about, for example, a table → the bot routes the question to a task area, picks a character that speaks for it (or the thread's character), and replies in that tone under that character's name and icon, replacing the "thinking" message. Failure: no character applies or the one stored is invalid, so the reply is in the plain voice and edits the "thinking" message in place.
3. An admin adds a character: the admin asks for a new character → the bot collects every required value and asks for what is missing, checks the request without storing it, shows the full definition, and stores it only after a clear yes. Failure: a rule fails (for example a template with a broadcast word), so the bot lists every problem and stores nothing.
4. An admin retires a character: the admin asks to remove a starter character → the bot says it will return at the next deploy and offers to switch it off instead. Failure: the name does not exist, so the bot says so and nothing is changed.
5. A deploy: a worker starts → the starter characters that are not yet stored are added, and stored ones are left as they are. Failure: the starter files or the database are unusable, so the problem is logged and the worker starts anyway.

## 7. Functional requirements

Roles are as in section 5. "Task area" is a skill of the bot, such as PR reminders or metadata. A character "speaks for" a set of features (PR reminders) and task areas.

| ID | Requirement | Priority | Goal | Acceptance criteria |
|---|---|---|---|---|
| FR-1 | Any Slack user sees a PR reminder in the wording, sender name and icon of a character that speaks for PR reminders. A wording field the character leaves out keeps the built-in wording. | Must | G1 | Given a usable character that speaks for PR reminders and a PR waiting in a thread, when a reminder is posted there, then the reply carries the character's sender name and icon and its wording, and each field the character does not define reads as the built-in wording. Given no usable character, the reminder is the built-in wording under the bot's own name. |
| FR-2 | Any Slack user sees an agent reply in the tone of a character, under its sender name and icon. The character is one that speaks for a task area the question was routed to; when none does, one that speaks for an always-loaded task area (the core one is a default for every task); when none does, the reply is in the plain voice. | Must | G1 | Given a usable character with a tone that speaks for the routed task area, when the bot replies, then the answer is posted under the character's name and icon and the "thinking" message is removed. Given none applies, then the "thinking" message is edited in place with the answer. |
| FR-3 | Any Slack user sees one character per thread. Once a character has spoken in a thread, later reminders and replies there use it while it stays enabled and valid, for 14 days after it was picked (`THREAD_CHARACTER_TTL_SECONDS`). A character that only speaks for PR reminders never speaks an agent reply, and one with no reminder wording never speaks a reminder. A character is picked at random among those that apply. | Must | G1 | Given a thread where a character spoke, when the bot posts again in it within 14 days, then it is the same character, also when a later question is routed to another task area. Given the stored character is switched off, removed or invalid, then another applicable character is picked. Known gap: in a thread whose stored character cannot speak the kind of message being posted (a reminder-only character and an agent reply, or the reverse), the other kind picks again at random and does not replace the stored character, so those messages may differ from one another (see section 13). |
| FR-4 | A bot admin and every user get a reply whose character changes only its tone. SQL, identifiers, numbers, URLs and tool arguments stay as the model would write them without a character, the formatting rules still apply, and who may use a tool or what a tool may do does not change. | Must | G2 | Given the same question asked with and without a character, then the SQL is the same and a non-admin is still refused an admin action. The instruction that protects this is fixed in code and a stored character cannot remove it. Whether the model follows it is checked by hand before release (section 13); it is not guaranteed by code. |
| FR-5 | Any Slack user sees reminders that are written by code from fixed templates. No model writes or rewrites them, and the only live mentions are the user IDs the requester named and the bot validated. Text from GitHub (a PR title) is shown escaped. | Must | G2 | Given a character whose template or a PR whose title contains `<!channel>`, `@here` or a link, when a reminder is posted, then no broadcast, channel link, user group or extra mention is live and the title shows as text. No model call is made to produce a reminder. |
| FR-6 | A bot admin can store only character text that cannot mention, broadcast or link, and that stays within size limits: a template at most 300 characters; 1 to 10 headers; a tone text at most 1,500 characters; a display name 1 to 80 characters; a name that is a lower-case slug of at most 64 characters; an icon that is an emoji or an https image. Each template may use only the placeholders its field allows. | Must | G2 | Given a template with `<` or `>`, `@channel`, `@here`, `@everyone`, a link with a scheme, `www.` or `mailto:`, an unknown placeholder, a missing required placeholder, or more than 300 characters, when an admin adds or changes a character, then nothing is stored and every problem is listed. The same rules apply to a stored character on every use (FR-7). A bare domain such as `example.com` is not caught (section 13). |
| FR-7 | Any Slack user is unaffected by a bad stored character, and a bot admin can see it. A character that fails these rules, for any reason including a hand edit of the stored data, is skipped with a warning and the others are still used; the admin's listing marks it invalid and gives the reason. | Must | G4 | Given a stored character that fails a rule, when a reminder or reply picks a character, then the bad one is never chosen and the others are; when an admin lists characters, then the bad one is marked invalid with its reason. A stored character of the wrong shape is reported as a problem, never as an error. |
| FR-8 | Any Slack user always gets the reminder or the reply. When no character applies, or the stored characters or the per-thread memory cannot be read, the bot uses the built-in voice. When the Slack app lacks the permission for a custom sender, the message is posted under the bot's own name and icon. | Must | G4 | Given the stored characters cannot be read, when a reminder runs or a question is asked, then it is posted in the built-in voice and a warning is logged. Given the Slack app lacks the permission, then the message is posted as the bot and not lost. |
| FR-9 | Any Slack user sees a scheduled question's summary and full answer in the character's voice. The header line, posted before the character is known, stays under the bot's name. | Should | G1 | Given a scheduled question and a character that applies, when it runs, then the header is under the bot's name and the summary and the answer reply are in the character's voice and under its name and icon. |
| FR-10 | A bot admin can list every stored character: name, sender name, whether it is enabled, what it speaks for, when it last changed, whether it is valid and why not, and any bound task area that does not exist. | Must | G3 | Given stored characters, when an admin asks, then each is listed with those facts, disabled and invalid ones marked, and bindings to unknown task areas flagged. |
| FR-11 | A bot admin can add a character, change it (including what it speaks for, and switching it on or off) and remove it, by asking the bot. Adding needs a name, a display name and at least one thing to speak for, and never overwrites an existing character. A change alters only the fields given, is checked as a whole, and stores nothing if a rule fails. The name cannot change. Two admins changing one character at once: the second is told it was changed and must repeat. Removing a character tells the admin when it will return at the next deploy and offers switching it off. | Must | G3 | Given an existing name, when an admin adds, then nothing changes and the admin is told. Given a change that makes the character invalid, then nothing is stored and the problems are listed. Given a character changed by someone else after it was read, then the change is refused. Given a starter character, when removed, then the reply says it returns at the next deploy. Characters are shared across all bots. |
| FR-12 | A bot admin can have a request checked without storing anything. A check that passes says "Valid. Nothing was stored yet."; the bot is told to show the full definition and store only after a clear yes. | Must (the check); Should (the yes, which is an instruction to the model, not enforced) | G3 | Given a valid request with the check on, when the admin asks, then the reply starts "Valid. Nothing was stored yet." and the character list is unchanged. Given an invalid request, the check lists every problem. |
| FR-13 | Only bot admins can use the character tools. A user who is not an admin is refused. A run that has read channel or file content (text someone else wrote) is offered only the read-only character tool, so such text cannot make the bot add, change or remove a character. | Must | G3, G2 | Given a user who is not an admin, when they ask to list, add, change or remove a character, then each is refused. Given a run that already read a channel, then add, change and remove are not offered or run, and the list is. |
| FR-14 | Five starter characters are available from the first deploy. When a worker starts, those not yet stored are added; stored ones are never changed or deleted, so admin edits survive every deploy. A starter character an admin removed comes back at the next deploy unless it was switched off. A problem with the starter files or the database is logged and never stops the worker. All five speak for PR reminders and for the PR reminder task area, and none is a default for other tasks. | Must | G5 | Given a fresh database, when a worker starts, then the five characters exist. Given an admin edited one, when a worker restarts, then the edit is kept. Given invalid starter files or an unreachable database, then the worker still starts, within 30 seconds. |

## 8. Non-functional requirements

| ID | Requirement | Target | How measured |
|---|---|---|---|
| NFR-1 | Authorisation: who may manage characters | 4 of 4 character tools (list, add, change, remove) refuse a user who is not a bot admin; 0 of them are available to a scheduled run | Automated tests of the dispatch for each tool and each caller, run by `make test` |
| NFR-2 | Mention and link safety of character text | 0 live mentions other than the validated requester-named user IDs; 0 live broadcasts, channel links or links with a scheme in a reminder, whoever wrote the stored text | Automated tests of validation and of reminder rendering with hostile text, including a PR title containing `<!channel>` |
| NFR-3 | A character is never a point of failure | 0 reminders or replies lost because the stored characters or the per-thread memory could not be read or a character was invalid; the message goes out in the built-in voice | Automated tests that make each store fail. No production metric exists (section 13) |
| NFR-4 | The worker starts despite a seeding problem | The seeding step is cut off after 30 seconds (`entrypoint.sh`) and the worker starts whatever its outcome | A test of the seeding step with invalid files and with an unreachable database; the 30 s bound is read from the start script |
| NFR-5 | Cost and latency of voicing | 0 additional model calls to pick a character or to render a reminder; a reply's system prompt grows by one fixed block plus the tone text, at most 1,500 characters. The extra token cost per reply is unknown | Test that a reminder makes no model call; the token cost is not measured (open) |
| NFR-6 | Reversibility | After all characters are switched off, the next reminder and the next reply are in the built-in voice, including in threads that had picked one | Check on a test workspace and an automated test of the pick |
| NFR-7 | Observability of skipped or degraded voice | Every skipped invalid character, unreadable store and missing Slack permission is logged at warning level; a bad character is warned about once per read, not once per thread | Log inspection in a test run |
| NFR-8 | Compatibility with what exists | With no usable character the reminder text is exactly the built-in wording it had before this feature; job names, the reminder schedule rules and PR status logic are unchanged | The existing reminder message tests pass with the built-in voice |
| NFR-9 | Privacy and data kept | Not affected: characters hold admin-written text only, no user data. The only per-thread data is which character speaks, kept 14 days (FR-3) | n/a |
| NFR-10 | Job duration and capacity | Not affected: a reminder run reads the stored characters once and then looks up only the per-thread character; reminder limits (threads reminded per run) are unchanged | n/a |
| NFR-11 | Accessibility and localisation | Not affected: output is Slack text. The built-in wording and the starter characters are English; that the wording stays English is an instruction to the agent, not enforced (section 13) | n/a |

## 9. Success metrics

No metric below was measured when the feature was built; none has a source. The old design's claim that more variety means fewer ignored reminders is the author's expectation, not a result.

| Metric | Baseline | Target | By when | Source |
|---|---|---|---|---|
| Share of reminded PR threads where a review follows a reminder | unknown: no requirement measures it | (open) | (open) | Would need a new query over reminder history, which does not exist |
| Characters in use (enabled and valid) | unknown in production; 5 starter characters ship with the bot | (open) | (open) | The admin's character listing (FR-10) |
| Reminders and replies that fell back to the built-in voice because of an unreadable store or an invalid character | unknown: only logged | 0 | (open) | Warning logs (NFR-7) |

## 10. Dependencies, rollout and timeline

- Depends on: PRD-004 (the reminder messages that take a voice), the bot's agent skills (a character binds to skill names), the stored characters, per-thread memory in the shared cache, and Slack's custom sender permission on each bot's Slack app (granted by the workspace operator, which needs a reinstall of the app; the bot still works without it).
- Rollout: the database change ships first, then the image; the first worker to start seeds the starter cast. Rollback to the built-in voice is to switch the characters off. Details are in RFC-005.
- Timeline: no dates are recorded for this feature (open).

## 11. Risks

| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|
| The model ignores the fixed voice rules and changes SQL or a number under a persona | unknown | Wrong data in an answer | The rules are fixed in code and tool permissions are enforced in code; a by-hand check compares SQL with and without a persona before binding a character to a data task area or to the core one (open whether it was run) | (open) |
| The model skips "show the definition and wait for a yes" when an admin changes a character | unknown | A wrong change is stored; undone by another change | Admin-only tools, every result validated, a voice cannot add a mention (instruction only, not enforced) | (open) |
| Write access to stored characters is wider than intended | unknown | The bot posts text the owners did not review | Every use re-validates the text; same owners as the agent's skills | Workspace operator (name not recorded) |
| A pointed tone aimed at a reviewer or author | unknown | A person feels targeted | Starter tones say to tease the wait, never a person; this is an instruction to the model and a convention for admins, not enforced | (open) |
| The Slack app lacks the custom sender permission | unknown | Messages post under the bot's name; one extra Slack call per message for up to 10 minutes | The bot falls back and remembers for 10 minutes | Workspace operator |

## 12. Decisions

- D1: The stored characters are the source of truth; the starter files only add missing names, and are not synced over the data. Reason: admins want to edit rows and chat changes must survive deploys. Alternatives: files as the source with a sync that replaces the data (a wording change needs a pull request and an image roll, and it overwrites admin edits); seeding from a migration (ties the files in the image to the database tool); an admin-run sync tool (the first design; a manual step); seeding only an empty table (never delivers a later character); fetching files from GitHub (needs a client and a token, conflicts with the data as source); wording in code, one class per character (every wording change needs a deploy).
- D2: Starter characters are seeded when a worker starts, without ever stopping it. Reason: no manual step after a deploy, and insert-only makes repeating it safe. Alternatives: see D1.
- D3: A thread keeps one character, picked once. Reason: a PR thread reminded every 30 minutes would otherwise hear a different character each time. Alternative: a new random character for each message.
- D4: Reminders are written by code from fixed templates; no model writes them. Reason: a model could emit a mention or a link, the text would vary between runs, and every run would cost a model call per thread. Alternative: a model writes each reminder in the character's voice (richer, rejected for those reasons).
- D5: A character speaks for features (messages code posts) and task areas (agent replies), never for a tool. Reason: the system prompt is built before any tool runs, so a tool binding could not change the call. Alternative: bind to tool names.
- D6: The "thinking" message is posted first, and a reply with a character is posted as new messages with the "thinking" message deleted. Reason: Slack cannot change the sender of an existing message, and routing first would delay the first sign of life by one model call. Alternative: route before the placeholder.
- D7: Characters are shared by all bots. Reason: nobody asked for a cast per bot. Alternative: a per-bot allowlist of characters, like the per-bot list of enabled skills.
- D8: None of the starter characters speaks for the core task area, so only PR reminders and the PR reminder task area are voiced by default. Reason: other tasks (SQL answers) should keep the plain voice until an admin chooses otherwise, after the by-hand SQL check.
- D9: Only a character that speaks for at least one task area, and has a tone text, may speak an agent reply; a character that speaks only for PR reminders never does. Reason: a feature-only character must not leak into a thread's answers. Origin: the current code and `CLAUDE.md`; the original design did not say it.

## 13. Open questions and assumptions

- (assumption) Five voices make repeated reminders easier to read as new messages, so fewer are ignored. Taken from the original design's business impact, not measured. Confirm with the product owner, or drop.
- (assumption) The wording of characters stays English. The agent skill tells the model to write in English; code does not enforce it. Confirm with the product owner.
- (open) Success measure and targets for section 9. Owner: product owner (not recorded).
- (open) Whether the by-hand checks in the original design were run: a reminder posted under a custom name is still skipped by the bot's own-message scan; a bot without the custom sender permission still posts; `chat.update` leaves the sender of the "thinking" message unchanged; five metadata questions return the same SQL with and without a persona. The documents do not record the outcome. Owner: RFC author.
- (open) Whether the starter copy and moods were reviewed by the author before the first production sync, as the original design said they would be, and whether the feature is deployed. The original design said "not deployed". Owner: RFC author.
- (open) A thread whose stored character cannot speak the kind of message being posted (FR-3) gets a fresh random pick for each message of that kind. Accept it or require the first usable character to be stored. Owner: product owner.
- (open) The add-character tool's description says the display name "defaults to name", but the tool requires it and refuses without it. Which is intended. Owner: RFC author.
- (open) A bare domain in a template (`example.com`) is not rejected; Slack may link it. Accepted in the original design because the writers are trusted admins. Confirm with the workspace operator.
- (open) Who owns write access to the stored characters and who reviews tone changes. Owner: workspace operator (not recorded).

## 14. Revision log

| Date | Change | Findings or reason |
|---|---|---|
| 2026-12-07 | PRD written after the feature was built (retrofit to the PRD-first workflow) | Requirements derived from the shipped code and RFC-005; the code wins where the old design differed (listed in RFC-005 Implementation notes) |
