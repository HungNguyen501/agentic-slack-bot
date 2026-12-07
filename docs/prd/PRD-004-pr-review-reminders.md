# PRD-004: PR review reminders

*Ask the bot whether pull requests shared in Slack are approved and have it remind the people who have not reviewed, once or on a schedule.*

| | |
|---|---|
| Status | Approved |
| Owner | (open) not recorded in the repo; the RFC author is hung@100xteam.ai, confirm who owns the product decisions |
| Reviewers | n/a, written after implementation as a retrofit; reviewers are not recorded |
| Last updated | 2026-12-07 |
| Related | [RFC-004](../rfc/RFC-004-pr-review-reminders.md) (design). Schedule storage and the scheduler: PRD-001 / [RFC-001](../rfc/RFC-001-scheduled-reports.md). The voice a reminder speaks in: PRD-005 / [RFC-005](../rfc/RFC-005-characters.md) |

## 1. Overview

People share GitHub pull request links in Slack, and some sit unreviewed because nobody remembers to chase them. Today a person has to scroll back and ask "any update on this PR?" in each thread. This feature lets a Slack user ask the bot to check the PRs shared in a thread or a channel against GitHub and to remind the people they name, in the thread where each PR was shared. A bot admin can make the check repeat on a schedule so no person has to act as the chaser. The problem statement comes from RFC-004; no measurement of how long PRs wait, or of how much the reminders help, is cited anywhere in the repo (see section 9 and 13).

## 2. Product type and size

- Type: service or API (a Slack bot, reached by mentioning it; no screen of its own).
- Size: medium. Two user-facing capabilities (a one-off check and a recurring reminder), one extra behaviour (marking finished PRs), several safety rules.
- Skipped sections: none. Accessibility is stated as "not affected" in section 8 rather than skipped. Section 10 is one short paragraph because the feature is already shipped.

## 3. Goals and non-goals

### Goals

- G1: A Slack user can find out which PRs shared in a thread or channel still wait for review, and have the people they name reminded in the thread where each PR was shared.
- G2: A bot admin can make that check repeat on a schedule that runs until it is removed, so nobody has to chase by hand.
- G3: A reminder can never be used to broadcast or spam: only the people the requester names are notified, the text is fixed by the product (no model writes it), and frequency and volume are capped.
- G4: The answer can be trusted: "approved" means what GitHub's Merge button means, and the bot never says nothing is waiting when its check was incomplete.
- G5: A thread shows at a glance which PRs are done: the bot marks the Slack message of a finished PR.
- G6: A failure in Slack, GitHub or the bot's own storage never ends a reminder by accident and never causes duplicate mentions.

### Non-goals

- Approving, merging, closing or commenting on a PR. The bot only reads from GitHub. (RFC-004 non-goal.)
- Working out who owes a review from the PR itself (its requested reviewers). It needs a GitHub-to-Slack user mapping that does not exist; the requester names people by hand. (RFC-004 non-goal, "possible follow-up".)
- Letting a one-off request read any channel other than the one it was made in. (RFC-004.)
- Real-time notification when a PR changes. The product checks on request or on a schedule, it does not react to GitHub events. (RFC-004 alternative, rejected.)
- Reading PR links posted inside thread replies when scanning a whole channel. Only top-level messages are scanned. (RFC-004 discussion, known gap.)
- A per-bot language or wording setting. (RFC-004 says it would be the next step; the wording itself is PRD-005.)

## 4. Scope

| In this release | Out of this release |
|---|---|
| One-off check of a thread, a channel's recent messages, or PR links typed in the request | Escalation or backing off after N reminders (RFC-004 discussion: not built) |
| Recurring reminder, admin-created, until removed or until an optional time limit | Reminders that work out the reviewers themselves (see non-goals) |
| Reminder posted in each PR's own thread, mentioning the named people | Removing the check mark when an approval is later withdrawn (RFC-004 discussion: not built) |
| Check mark / cross on the Slack message of a finished PR | Several GitHub installations (repos in more than one organisation) |
| Refusing unsafe or incomplete requests with a clear message | A cooldown that limits how often one-off checks can mention people (RFC-004 discussion: "add if misuse shows up") |

## 5. Users

- **Any user** who can mention the bot in a channel it is in: asks for the one-off check and names who to remind.
- **Bot admin** (a user listed in the bot's `admin_users`): creates, lists and removes recurring reminders. Recurring reminders are an admin action because they are a schedule.
- **Person reminded**: a Slack user the requester named. They see a mention in a PR thread and take no action in the product.
- **Slack app / GitHub administrator** (operations): decides which Slack scopes the bot app has and which repositories its GitHub credentials can read; this bounds what the feature can see.

What blocks them today: someone has to remember to chase, and has to find each PR thread by hand.

## 6. User journeys

1. One-off check in a thread: a user writes "@bot remind @alice @bob to review this PR" in a thread holding one PR link, the bot checks GitHub and replies in that thread; if the PR waits for review, alice and bob are mentioned in it. Failure: the user names nobody, the bot asks "who should I remind?" and does nothing until told.
2. One-off check of a channel: a user asks for the PRs in the channel in the last 3 days, naming people, the bot reminds in the thread of each waiting PR and replies with how many threads it reminded. Failure: the bot is not in the channel or lacks the scope, the bot says so and tells the user what to fix.
3. Recurring reminder: an admin asks for "a PR check in this channel every 30 minutes" naming people, the bot saves it, runs a first check if the current time is within the hours the schedule allows, and replies with the reminder's id. Every due tick it mentions the people in the thread of each waiting PR, and stays silent when nothing waits. Failure: the schedule is too frequent, the bot refuses and offers the minimum.
4. Stopping: an admin says "remove reminder <id>" (the id is in every reminder), the bot removes it. Or the optional time limit passes, the bot posts one note in the thread it was requested in and stops.
5. A PR finishes: the PR is approved, merged or closed, the next check puts a check mark or a cross on the Slack message that shared it, and that PR stops appearing in reminders. Failure: Slack refuses the reaction, the reminders still go out.

## 7. Functional requirements

| ID | Requirement | Priority | Goal | Acceptance criteria |
|---|---|---|---|---|
| FR-1 | **One-off check (any user).** A user can ask the bot to check the PRs linked in the current thread, in the current channel's recent top-level messages (default 72 hours back, at most 336), or in links typed in the request, and get a summary of how many wait for review, wait on the author, and are approved, merged, closed or draft. | Must | G1 | Given a user mentions the bot in a thread that links a PR and names a person, when the check runs, then the bot replies in that thread with counts for that PR. Given a lookback longer than 336 hours, then 336 is used. Given the request was made in channel A, then no other channel's messages are read. |
| FR-2 | **Reminder placement (any user, bot admin).** A reminder is a reply in the thread of the Slack message that holds the PR link, never a new top-level message. PRs sharing a thread get one message that lists each waiting PR and how long it has waited. When a PR is linked in several messages, the most recent one's thread is used. A PR link typed in the request is reminded in the request's own thread. | Must | G1 | Given two waiting PRs linked in the same thread, when the check runs, then that thread gets one reminder listing both. Given a PR linked in a top-level message, then the reminder starts a thread on that message. Given a PR linked in two messages, then only the newer message's thread is reminded. |
| FR-3 | **Name who to remind (any user, bot admin).** A reminder needs at least one named person. A request that names nobody is refused with "Who should I remind?" before Slack or GitHub is read, and the bot asks the user. | Must | G3 | Given a request with no @mention, when the tool runs, then nothing is read or posted and the reply asks who to remind. |
| FR-4 | **Mentions are individuals only (any user, bot admin).** The only people a reminder can notify are Slack users the requester mentioned, at most 10 distinct. Channel-wide mentions (`@channel`, `@here`, `@everyone`), user groups, plain names and anything taken from a Slack message or from GitHub text are never notified. Text from GitHub shown in a reminder (a PR title) cannot create a mention or a link. | Must | G3 | Given a request whose mentions include `@here`, a user group, or an 11th person, then it is refused with a message saying so and nothing is posted. Given a PR title containing `<!channel>`, then the posted reminder shows it as plain text and notifies no one. |
| FR-5 | **Reminder text is not model-written (any user, bot admin).** The text of a reminder, its footer and its closing notes are produced from fixed wording (the default voice, or a character's voice, see PRD-005); no language model writes or rewrites them. The bot's reply to the requester summarises what was done (threads reminded, PRs unreadable, messages marked) and is relayed by the agent. | Must | G3 | Given the same PRs and people, when a reminder is posted, then its wording is one of the fixed templates; given a scheduled tick, then no model call is made. |
| FR-6 | **Status the way GitHub's Merge button sees it (any user, bot admin).** A PR is "waiting for review", "waiting on the author" (changes requested), "approved", "merged", "closed without merging", or "draft". Only "waiting for review" mentions people. Where the repository has no required-review rule, the latest review of each reviewer decides: an approval with no change request is approved, any change request is waiting on the author, otherwise waiting for review. A PR the bot's GitHub credentials cannot see is reported as "can't access" with its link only. A one-off check lists a PR waiting on the author without mentioning anyone; a recurring tick posts nothing for a thread whose only news is changes requested. | Must | G4 | Given each of the six states, when checked, then only the waiting-for-review PRs produce a mention. Given a PR in a private repository outside the credentials' reach, then the reply counts it as unreadable and shows no title. |
| FR-7 | **No false all-clear (any user, bot admin).** If a check was incomplete (more than 100 PRs so the oldest were not checked, a PR GitHub could not return, or a channel with more than 1,000 messages in the window), the one-off summary says it cannot confirm nothing is waiting. An incomplete check never ends a recurring reminder. | Must | G4 | Given 101 PRs in the window and none waiting among the 100 checked, then the summary says one PR was not checked and does not say nothing is waiting. |
| FR-8 | **Ask which PR (any user).** For a one-off check in a thread that links several PRs when the request names none, the bot posts nothing, lists the PRs (up to 10, then a count) and asks which to remind or whether to remind all. A request that types PR links checks only those links and ignores the rest of the thread or channel. | Should | G1 | Given a thread with three PR links and a request naming none, when the check runs, then nothing is posted and the reply lists the three. Given a request typing one link, then only that PR is checked. |
| FR-9 | **Create a recurring reminder (bot admin).** An admin can create a recurring reminder for the current thread or for a channel (scope thread or channel, with the lookback of FR-1), naming the people, written as a cron expression in a timezone (default Asia/Ho_Chi_Minh, or the one the request names). The hours and days it may post are part of that expression: unless the requester says otherwise the agent writes weekdays 08:00 to 17:59. A non-admin is refused. A schedule that can run more often than every 30 minutes is refused. If the current time is inside the schedule's hours and days, one check runs right away; otherwise the first check waits for the first due tick. The reply gives the reminder's id, the cron and the timezone. | Must | G2 | Given a non-admin asks, then no reminder is created. Given `*/10 * * * *`, then it is refused as too frequent. Given a valid schedule requested outside its hours, then it is saved, nothing is read or posted, and the reply says the first check waits. |
| FR-10 | **Runs until removed (bot admin).** A recurring reminder keeps running, including when nothing waits yet, until an admin removes it by id. On every due tick it reminds in the thread of each PR waiting for review and posts nothing when none waits. Every reminder message ends with the id and how to stop it. | Must | G2 | Given a reminder with nothing waiting, when ticks pass, then it posts nothing and stays active. Given an admin asks to remove the id, then no further tick posts. |
| FR-11 | **Automatic end (bot admin).** A recurring reminder ends by itself only when (a) the requester asked for a time limit (at most one year, 8,760 hours) and it has passed, (b) the bot can no longer read the channel (not a member, missing scope, archived, not found), or (c) its saved settings are unreadable. For (a) and (b) the bot posts one note in the thread the reminder was requested in saying why. | Must | G2 | Given a reminder with a 72-hour limit, when a tick runs after 72 hours, then one note is posted and no later tick posts. Given the bot is removed from the channel, then one note naming the Slack error is posted and the reminder ends. Given no time limit, then age alone never ends it. |
| FR-12 | **No duplicates, bounded count (bot admin).** Asking for a reminder that already exists (same channel, same scope, same people, and for thread scope the same thread) creates nothing, posts nothing, and returns the existing reminder's id, saying how to change its schedule. A bot can have at most 5 active reminders per channel; two simultaneous requests cannot both exceed it. | Must | G3 | Given the same request twice, then one reminder exists and the second reply gives its id. Given 5 active reminders in a channel, then a sixth different one is refused. |
| FR-13 | **Volume per run (bot admin, any user).** One run reminds at most 25 threads. When more threads wait, the ones reminded longest ago (or never) go first so they take turns, and the rest are counted as deferred. A recurring tick skips a thread reminded in the last 15 minutes. | Must | G3 | Given 30 waiting threads, when a run executes, then 25 get a message and the summary or log counts 5 deferred; the next run reminds those 5 first. |
| FR-14 | **No repeated mentions on failure (bot admin).** A scheduled reminder job that fails is not retried automatically; the next due tick is the retry. A failed post to one thread is skipped and does not count as having reminded that thread, and does not stop the other threads. If the first check at creation posts reminders but cannot save its progress, the reminder is kept and the reply warns the next run may remind those threads again. | Must | G6 | Given GitHub is unreachable on a tick, then nothing is posted and the reminder stays active. Given one thread cannot be posted in, then the others are still reminded. |
| FR-15 | **Mark finished PRs (any user, bot admin).** Every check, one-off or scheduled, adds a check mark to the Slack message that shared a PR that is approved or merged, and a cross to one closed without merging, once. A message is marked only when every PR it links finished the same way; a message that already has either mark from anyone is skipped; a PR typed in the request is never marked (its message is the request). At most 25 messages are marked per run. If marking fails the reminders still go out. The one-off summary says how many messages were marked. | Should | G5 | Given a message linking two approved PRs, then it gets the check mark. Given a message linking one merged and one closed-without-merging PR, then it is left alone. Given the bot lacks the reaction permission, then reminders are still posted and no error reaches the user. |
| FR-16 | **Channel access problems are explained (any user, bot admin).** If the bot cannot read the requested channel, the reply says why in plain words (not a member, missing history scopes, archived, not found) and what to do; it does not report "nothing found". | Should | G4 | Given the bot is not in the channel, when a check is requested, then the reply asks the user to invite the bot. |

## 8. Non-functional requirements

| ID | Requirement | Target | How measured |
|---|---|---|---|
| NFR-1 | Who may use it | One-off check: any user who can mention the bot. Creating, listing and removing recurring reminders: bot admins only. 0 reminders created by a non-admin. Also, in a run that has already read channel or file content for analysis, the PR tools are not offered or run (the run is limited to read-only tools). | Tests of the dispatch rules; manual check as a non-admin in a dev channel. |
| NFR-2 | Mention safety | 0 live mentions in a posted reminder other than the validated individual users (at most 10) the requester named; 0 channel-wide mentions; text from GitHub is escaped. | Tests that render reminders with hostile titles and mentions (RFC-004 Testing). |
| NFR-3 | What a reminder can expose | Only a PR's link, title, and age, for PRs the bot's GitHub credentials can read, in the channel thread where the link was shared. Because any channel member can paste a link, a broadly scoped credential could show the title of a private PR to someone who cannot open it on GitHub. The one-off check reads only the channel it was asked in; a recurring reminder reads only its watched channel, which the bot must be a member of. | Review of the credential's repository scope at rollout (owner: Slack/GitHub administrator, see section 13); tests that no other channel is read. |
| NFR-4 | Frequency and size caps | Recurring: minimum interval 30 minutes; at most 5 active per channel per bot. Per run: at most 100 PRs checked, 25 threads reminded, 25 messages marked, 10 people mentioned, 1,000 channel messages scanned, lookback at most 336 hours (14 days). Time limit at most 8,760 hours. Source: `AgentConfigs` in `src/common/configs.py`. | Validation tests on each limit; log of a run shows counts. |
| NFR-5 | Job duration | A scheduled reminder job is cut off after 300 seconds (set when the scheduler enqueues it). A one-off check runs inside the mention job, which is cut off after 600 seconds. Posts to one channel are spaced about 1 second apart, and a rate-limit wait is capped at 30 seconds. Sources: `scheduler/app.py`, `receiver/app.py`, `PrRemindersConfigs`. | Worker logs show job duration; no formal measurement exists. |
| NFR-6 | Timeliness of a scheduled reminder | A due reminder is queued within one scheduler interval (default 180 seconds, `SCHEDULER_INTERVAL`) of its cron time; hours and days outside the cron never fire. | Scheduler log line "Enqueued pr_reminder" against the cron time. |
| NFR-7 | Cost per use | A scheduled tick makes 0 language-model calls. A one-off check costs the model calls of the agent turn that handles the request; their number is not measured here (unknown). | Code: the reminder service has no model client; model usage in the agent turn is out of this PRD. |
| NFR-8 | Behaviour when a dependency is down | No reminder is ever lost or duplicated by an outage: it stays active and resumes at the next due tick after recovery. GitHub down: nothing is posted, no all-clear is claimed, the one-off reply shows an error, a scheduled job fails and is retried by the next tick. Slack read down: same. Slack post or reaction failure: logged, that thread or mark is skipped, others continue. Supabase down: the scheduler logs the failure and tries again after one interval (180 seconds by default); creating a reminder fails with an error; a running job fails and is retried by the next tick. Redis down: the queue and the scheduler's duplicate guard are unavailable so no scheduled reminder fires until it is back; a missing thread voice falls back to the default wording. No availability percentage is set (open). | Failure-path tests (RFC-004 Testing); logs. |
| NFR-9 | Stored data and retention | A reminder row keeps the Slack user IDs of the people to remind, the creator's ID, the channel, the thread it was requested in, the schedule, and the time each thread was last reminded. No message text is stored. A reminder that ended automatically keeps its row (marked ended); only an explicit removal deletes it. There is no automatic purge (retention period is open). | Inspection of the stored row; migrations in `src/migrations/`. |
| NFR-10 | Language | Default reminder wording, tool replies and notes are English; the agent replies in the language the user wrote in; a character may use any language. There is no per-bot setting. | Review of the default wording; manual check. |
| NFR-11 | Observability | Every scheduled tick logs how many PRs were checked (by state), how many threads were posted and how many messages marked. No alert or dashboard exists for failed reminder jobs (open). | Worker log line per tick. |
| NFR-12 | Accessibility | Not affected: output is Slack text; status is always written in words, emoji are decoration. | n/a |

## 9. Success metrics

| Metric | Baseline | Target | By when | Source |
|---|---|---|---|---|
| Time from a PR being shared in Slack to its first approval | unknown: nobody measures it today | (open) | (open) | Would need GitHub timestamps matched to Slack messages; no source exists |
| Reduction in manual "any update on this PR?" follow-ups | unknown | (open) | (open) | No source exists; the RFC asserts the benefit without a citation, see section 13 |
| Reminders posted per week, and share of ticks that post nothing | unknown | no target set | n/a | Worker log line per tick (NFR-11), not aggregated anywhere |
| Complaints about unwanted mentions | unknown | (open) | (open) | Team feedback; no channel defined |

## 10. Dependencies, rollout and timeline

Shipped: RFC-004 (status Implemented). Depends on: the schedule store, scheduler and cron checks of PRD-001 / RFC-001; Slack scopes for reading channel history (public and private) and for adding reactions (every bot's Slack app must be reinstalled after adding them, without the reaction scope only the marks are lost); GitHub credentials that can read the repositories to cover; the job queue and database. Wording and voice: PRD-005. No milestones or dates are recorded in the repo.

## 11. Risks

| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|
| One-off checks can mention up to 10 people per request with no cooldown, so a user can spam; a mention job that fails after posting is retried (up to 3 times) and could repeat the reminders | not assessed | not assessed | The RFC proposes a per-thread cooldown "if misuse shows up"; not built | (open) |
| The model writes a cron with no hour limit and the bot pings at night | not assessed | not assessed | The skill defaults to weekdays 08:00-17:59 and tells the agent to restate the schedule; a server-side guard is the RFC's suggested next step | (open) |
| A broadly scoped GitHub credential shows a private PR's title to channel members who cannot open it | not assessed | not assessed | Scope the credential's repositories at rollout | Slack/GitHub administrator (open: name) |
| A PR whose approval is later withdrawn keeps its check mark | not assessed | not assessed | None built; removing it needs the bot to recognise its own reaction | (open) |
| PR links in thread replies are missed in channel scope | not assessed | not assessed | The tool description says top-level only; reading replies costs one call per thread | (open) |

## 12. Decisions

- D1: Recurring reminders reuse the existing schedule store and scheduler. Reason: no second table or scheduler query. Alternatives (RFC-004): run them as ordinary scheduled questions (about three model calls per run, a new top-level post each time, cannot stay quiet or stop itself); a table of their own (cleaner constraints, more code).
- D2: A reminder is posted in each PR's own thread. Reason: the nudge lands next to the PR's discussion. Alternative (RFC-004): one consolidated thread per reminder.
- D3: A recurring reminder runs until removed; a time limit is opt-in per request. Reason: new PRs keep being shared and a stop note read as the bot quitting. Alternative (RFC-004): stop when nothing waits, with a 7-day lifetime (the first version).
- D4: The bot polls Slack history and GitHub on request or schedule. Reason: it also covers "what was posted in the last 3 days" and needs no public endpoint. Alternative (RFC-004): GitHub webhooks or the GitHub Slack app.
- D5: Every PR link in the thread or channel is tracked, not only those posted with a bot mention. Alternative (RFC-004): only mentioned PRs, which breaks "PRs in this channel".
- D6: "Approved" follows GitHub's own review decision (what the Merge button honours), not "one approving review". Alternative (RFC-004): at least one approval, which can call a PR approved while merging is blocked.
- D7: The requester names the people; there is no default and no group mention. Source: RFC-004 requirements; alternatives for working it out are a non-goal.
- D8: A one-off check is open to any user; creating a recurring reminder is admin-only. Source: RFC-004 requirements (existing schedule rule).
- D9: Reminder text is fixed wording filled in by code; no model writes it. Source: RFC-004 and RFC-005 ("the reminder rules say no LLM rewrites the text").

## 13. Open questions and assumptions

- (assumption) Reminding people shortens PR review time and removes manual chasing. RFC-004 states it as business impact with no data. Confirm with: the product owner, once a baseline exists.
- (open) Who is the product owner of this feature? Not recorded. Needed by: before the next change to this PRD.
- (open) Baseline and target for time-to-approval, and whether to measure it at all. Owner: product owner.
- (open) Should ended reminder rows be purged, and after how long? Owner: product owner.
- (open) Should one-off checks get a cooldown and should a retried mention job be protected from repeating reminders? RFC-004 raises the cooldown and defers it. Owner: engineering lead.
- (open) Should the default timezone (Asia/Ho_Chi_Minh) and wording language become a per-bot setting? RFC-004 calls it a next step. Owner: product owner.
- (open) Which repositories does the GitHub credential of each environment cover, and are all Slack apps internal (not distributed), since Slack applies stricter history rate limits to distributed apps? Owner: Slack/GitHub administrator.
- (open) Is the scheduler restarted automatically if Redis is down when it checks a reminder? The loop only catches database read errors; the repo's compose file restarts services, the production compose file is in the separate infra repo and was not checked. Owner: operations.
- (open) Does anyone want an alert for failed reminder jobs and an availability target for the feature? Owner: operations.

## 14. Revision log

| Date | Change | Findings or reason |
|---|---|---|
| 2026-12-07 | PRD written for an already implemented feature (retrofit to the PRD-first workflow); requirements derived from the code and RFC-004 | Retrofit: the feature predates the PRD. Where RFC-004 and the code differed, the code was used (listed in RFC-004 "Implementation notes") |
