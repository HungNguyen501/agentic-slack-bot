# PRD-001: Scheduled reports

| | |
|---|---|
| Status | Approved |
| Owner | (open) the product owner is not recorded. Author of the original design document: hung@100xteam.ai |
| Reviewers | n/a, written after the feature was implemented; reviewers are not recorded |
| Last updated | 2026-12-07 |
| Related | RFC: [RFC-001 Scheduled reports](../rfc/RFC-001-scheduled-reports.md). Later features that reuse this feature's schedule store and polling loop (not requirements of this PRD): PR review reminders (RFC-004), dataset sync, channel analysis run as a schedule's owner (RFC-006) |

## 1. Overview

People who need the same Databricks answer every day or week (failed jobs, billing summaries) have to remember to ask the bot each time, or someone has to build a separate reporting tool. Scheduled reports let a bot admin tell the bot, in a normal Slack message, to ask itself a question on a recurring cadence and post the answer into a channel as a new thread. The feature exists and is in use; this PRD records what it must do today, so that later changes are checked against it. Nobody has measured how many schedules exist or how often they fire on time (see section 9).

## 2. Product type and size

- Type: service or API (a Slack bot; the user interface is Slack messages)
- Size: small
- Skipped sections: none. Timeline in section 10 is one line because the feature is already released.

## 3. Goals and non-goals

### Goals

- G1: A bot admin can make any question the bot can already answer repeat on a recurring cadence and land in a chosen Slack channel, with no dashboard, ticket or deploy.
- G2: Only a bot's designated admins can create, change or remove schedules, and an admin can only touch the schedules of their own bot.
- G3: A schedule fires once per due time, close to that time, and one broken schedule or a short outage does not stop the others.
- G4: Every firing is readable and continuable in Slack: a new thread holding the question, a short summary and the full answer, and a visible message when the run fails.
- G5: A scheduled run gets exactly the knowledge and data access of an interactive question and no extra privileges: it has no requesting user, so it cannot change anything that needs a person's authorisation.
- G6: Several bots can each have their own schedules, and older schedules that name no bot keep running.

### Non-goals

- A schedule management screen or command syntax: scheduling is one more thing the bot understands in plain language (D1).
- Pausing a schedule: "pause" or "disable" is treated as remove, and the admin re-adds it later.
- Catching up firings that were due while the scheduler was down or could not read the schedules (see FR-7, open question 3).
- Per-schedule run history or delivery receipts beyond the Slack thread itself.
- Delivering anywhere other than a Slack channel.
- Local time zones for scheduled questions: they are read in UTC (D2). Other recurring job kinds that share the same store (PR reminders, dataset sync) have their own PRDs or RFCs.

## 4. Scope

| In this release | Out of this release |
|---|---|
| List, add, update and remove scheduled questions by chatting with the bot | A UI or slash command for schedules |
| Firing a question on a 5-field cron expression, read in UTC | Time zone choice for a scheduled question; sub-minute cadence |
| Posting each firing as a new thread: question, summary, full answer | Posting into an existing thread; non-Slack destinations |
| Admin-only, per-bot management | Fine-grained roles (for example read-only viewers of the schedule list) |
| A scheduled run that cannot use admin tools except channel analysis as the schedule's owner | A scheduled run that can request data access, manage schedules or approve anything |
| Legacy schedules with no owning bot run under the default bot | A migration that gives legacy schedules an owner (open question 7) |
| Retrying a firing whose job failed, up to a fixed count | Replaying firings missed during an outage; an alert when a firing is lost |

## 5. Users

- **Bot admin** (a Slack user listed in the bot's `admin_users`): decides which recurring reports exist. Today they must remember or ask by hand, or build a tool outside Slack.
- **Any Slack user in the destination channel**: reads the posted thread and may reply to it with a follow-up question, as with any bot thread. They cannot manage schedules.
- **A scheduled run** (the bot acting on its own at the due time, no requesting user): needs to answer a question unattended and must not hold an admin's powers beyond the one the schedule's owner granted (FR-13).
- **Operator** (whoever deploys and watches the services): needs a lost or failed firing to be visible in logs, and the scheduler to survive a bad row or a database blip.

## 6. User journeys

1. Add a report: a bot admin mentions the bot, "every weekday at 9am (UTC) ask which jobs failed overnight, post in <channel>" → the bot checks the admin is authorised, stores the schedule and replies with its id → at the next due time the thread appears. Failure: a non-admin gets "You are not authorized to manage schedules." and nothing is stored.
2. A report fires: the scheduler sees a schedule is due → the bot posts "Scheduled question: _<question>_" as a new thread → runs the question → edits the first message to add a short summary → posts the full answer as a reply in the thread. Failure: the agent or the data source errors → the thread says "Sorry, I ran into an error while processing the scheduled question." (instead of staying on the question alone).
3. Follow up: a user replies in the report thread mentioning the bot → the bot answers with the report as context. Failure: none specific; the same limits as any thread apply.
4. Change or retire a report: an admin asks the bot to list the schedules, then to update or remove one by id → the bot confirms. Failure: an id that belongs to another bot, or a PR reminder row for an update, answers "not found" and changes nothing.
5. The system is unhealthy: the schedule database cannot be read at a tick → the scheduler logs it and tries again next cycle; nothing is posted for that cycle (FR-9).

## 7. Functional requirements

Roles are the ones the code defines: bot admin = user in `bot.admin_users`; any user = every other Slack user; scheduled run = a run with no requesting user.

| ID | Requirement | Priority | Goal | Acceptance criteria |
|---|---|---|---|---|
| FR-1 | A bot admin can add a scheduled question by giving a 5-field cron expression, a destination channel ID and a question text, in plain language to the bot. The cron is read in UTC. The bot confirms with the new schedule's id. The schedule needs no deploy and is picked up by the next scheduler cycle. | Must | G1 | Given a bot admin, when they ask the bot to add a schedule with cron, channel and question, then the bot replies with a schedule id, a later list shows that schedule, and the question fires at its next due time with no restart. |
| FR-2 | A bot admin can list the active schedules of their bot, including legacy schedules that name no bot. Each entry shows id, cron, time zone, channel, owner (the Slack user whose access it runs with, or `-` if none recorded) and question. A schedule that has ended is not listed. | Must | G1, G2 | Given a bot admin and three active schedules (own bot, legacy, another bot's), when they ask to list, then the reply shows the own-bot and legacy ones with those columns and not the other bot's. With none, the reply is "No schedules configured." |
| FR-3 | A bot admin can change the cron, channel or question of one scheduled question of their bot (or a legacy one) by id, passing only the fields to change. The editing admin becomes the schedule's owner when something changes. A request with no field to change, an unknown id, another bot's schedule or a non-question schedule (a PR reminder, a dataset sync) changes nothing and answers "not found or no fields to update". | Must | G1, G2 | Given an own-bot question schedule, when an admin updates its cron, then the next list shows the new cron and the admin as owner. Given another bot's id or a reminder's id, then nothing changes and the reply says not found. |
| FR-4 | A bot admin can permanently remove a schedule of their bot (or a legacy one) by id. An id that is unknown or belongs to another bot answers "not found" and removes nothing. | Must | G1, G2 | Given an own-bot schedule, when an admin removes it, then it is gone from the list and never fires again. Given another bot's id, then the reply says not found and that schedule still fires. |
| FR-5 | Only bot admins can list, add, update or remove schedules. Any other user gets the fixed refusal "You are not authorized to manage schedules." and no partial result. | Must | G2 | Given a user who is not in the bot's admin list, when they ask to list, add, update or remove, then the reply is the fixed refusal, no schedule is created, changed or removed, and no schedule is shown. |
| FR-6 | A bot admin cannot see, change or remove schedules that belong to another bot. Legacy schedules that name no bot are manageable by the admins of every bot. | Must | G2, G6 | Given schedules owned by bots A and B and a legacy one, when an admin of A lists, updates and removes by id, then only A's and the legacy one are visible and changeable; B's behave as not found. |
| FR-7 | A schedule is posted when its most recent due time falls within the last polling interval (`SCHEDULER_INTERVAL`, default 180 s), counted from the moment the scheduler looks. A due time that passed while the scheduler was not looking (down, or unable to read the schedules for the whole interval) is not posted later. | Must | G3 | Given a schedule due at 09:00 UTC and a running scheduler, when the cycle after 09:00 runs, then the question is enqueued for that due time within the interval. Given the scheduler was stopped across 09:00 and restarted at 09:10, then no 09:00 run is posted. |
| FR-8 | A due time fires at most once, including when the scheduler checks several times inside the interval or restarts. | Must | G3 | Given a schedule that was already enqueued for its 09:00 due time, when the scheduler checks again before 09:03 or restarts, then no second run is enqueued for 09:00. |
| FR-9 | A schedule with an invalid cron expression or unknown time zone is skipped and logged, and the other schedules still fire. A failure reading the schedules is logged and retried at the next cycle; the scheduler does not stop. | Must | G3 | Given one schedule with a malformed cron and one valid due schedule, when a cycle runs, then the valid one is enqueued and a warning is logged for the bad one. Given the schedule store is unreadable at a cycle, then an error is logged and the next cycle runs normally. |
| FR-10 | Each firing starts a new thread in the schedule's channel: first a message with the question ("Scheduled question: _<question>_"); when the answer is ready, that message shows the question plus a short summary, and the full answer is posted as replies under it, split into messages of at most 3 000 characters. If a character (voice) applies, the replies and the summary use it. If the summary cannot be produced, the full answer stands in for it. | Must | G4 | Given a due schedule, when it fires, then the channel gets a new top-level message with the question, which is edited to include a summary, and the full answer appears as thread replies. A reply is never longer than 3 000 characters. |
| FR-11 | If the question cannot be answered (the agent errors), the thread holds the message "Sorry, I ran into an error while processing the scheduled question." in place of the summary and the answer, so the failure is visible in the channel. | Must | G4 | Given the answering step raises an error, when the schedule fires, then the thread's first message shows the question plus that apology and one reply carries it too; no error is hidden from the channel. |
| FR-12 | A scheduled question is answered by the same flow as an interactive question: the same knowledge (skills), the same data access, the same tools it may call. There is no separate, narrower path for what a schedule may ask. | Must | G5 | Given the same question asked interactively and scheduled, when each is answered, then both use the same skill selection and the same tool set (apart from FR-13's limits on admin tools). |
| FR-13 | A scheduled run has no requesting user. It cannot use the schedule, dataset-sync, character, access-request or secret tools. The one exception is channel analysis (reading a channel's messages and files): it runs as the schedule's owner, who must still be a bot admin and, for a private channel, a member of it, checked on every run. A schedule with no recorded owner is refused channel reading. After a run reads channel content, only read-only tools stay available for the rest of that run. | Must | G5 | Given a scheduled question that tries to add a schedule or request access, then the tool answers "not authorized". Given a scheduled channel read for an owner who is no longer an admin or no longer in the private channel, then the read is refused and the thread says so. Given a schedule with no owner, then channel reading is refused. |
| FR-14 | A schedule runs through the bot that owns it. A schedule with no owning bot (created before multi-bot support) runs under the bot whose id is `default`; if no active bot has that id the firing fails and posts nothing. | Must | G6 | Given a schedule owned by bot A, when it fires, then the thread is posted with bot A's Slack identity. Given a legacy schedule and an active bot `default`, then it posts under `default`; with no such bot, then nothing is posted. |
| FR-15 | When the firing's job fails for a reason the run does not handle itself (for example Slack refusing a post), the system retries it up to 3 more times, after 10 s, 30 s and 60 s. A failure of the answering step is not retried: it is reported in the thread (FR-11). | Should | G3 | Given Slack refuses the first post of a firing, when the job fails, then it is attempted again after 10 s, then 30 s, then 60 s, and is then given up. |
| FR-16 | Any user can reply in a scheduled thread, mentioning the bot, and get an answer that has the scheduled question and answer as context. | Should | G4 | Given a posted scheduled thread, when a user replies mentioning the bot with "break that down by workspace", then the bot answers in the thread using the scheduled answer as context. |

## 8. Non-functional requirements

| ID | Requirement | Target | How measured |
|---|---|---|---|
| NFR-1 | Authorisation: every schedule tool call by a user outside the bot's admin list is refused, and no admin of one bot can read or change another bot's schedules. | 0 successful schedule changes or reads by a non-admin; 0 cross-bot changes (legacy ownerless schedules excepted, FR-6) | Automated tests of the tool handlers and the schedule store (`tests/schedules/`), plus a manual check from a non-admin account after a change to this area |
| NFR-2 | Data exposure: a scheduled answer is posted to the channel the admin chose. Database query results in it are capped at 200 rows (`DatabricksConfigs.MAX_ROWS`). Channel contents are read only as the schedule's owner, who must be an admin and, for a private channel, a member, rechecked on every run. The bot does not check that the channel exists, that the admin can see it or that the bot is a member when the schedule is added (open question 5). | 200 rows per query; owner re-checked on every scheduled channel read | Tests of the query cap and of the unattended-run tool policy (`tests/scheduler`, `tests/worker/test_tasks.py`); review of the channel an admin names |
| NFR-3 | Timeliness: a due schedule is enqueued within one polling interval. | At most `SCHEDULER_INTERVAL` seconds after the due time, default 180 s (`common/configs.py`; set to 180 in `docker-compose.yml`). Time from enqueue to the first Slack post: not measured (open question 4) | Scheduler log line "Enqueued question channel=... cron=..." compared with the cron time |
| NFR-4 | Job runtime: one scheduled run, including the agent loop, may take at most 600 s before the worker stops it. The agent loop makes at most 10 tool-call iterations. | 600 s per job (`job_timeout`), 10 iterations (`agent/agent.py`) | Job timeout set where the scheduler enqueues; worker log of the run duration |
| NFR-5 | Duplicate-firing guard durability: the record of "this due time already fired" survives a scheduler restart for 24 h. | 86 400 s retention (the scheduler's marker expiry); survives a scheduler restart provided the shared Redis keeps its data. Whether production Redis persists data is not stated in this repo (assumption A1) | Restart the scheduler between two cycles inside one interval and check that the second does not enqueue |
| NFR-6 | Behaviour when a dependency is down. Schedule store (Supabase) unreadable at the scheduler: the cycle logs and retries at the next cycle; due times that pass in the meantime are lost (FR-7). Schedule store unreadable at the worker: the bot cannot be loaded, the job fails and is retried per FR-15. Redis unavailable at the scheduler: the scheduler process exits on the error and is restarted by the container policy (`restart: unless-stopped`); nothing is enqueued meanwhile. Slack down: the post fails, the job is retried per FR-15, then dropped. OpenAI or Databricks down: the answering step reports the error in the thread (FR-11); a failed summary falls back to the full answer. | Retries 3 at 10/30/60 s for job failures; scheduler loop survives a Supabase read failure | Fault injection in tests (`tests/scheduler/test_app.py`, `tests/worker/test_tasks.py`); logs |
| NFR-7 | Cost per use: each firing makes one skill-router model call, up to 10 tool-loop model calls (one more if the limit is hit), and one summary call limited to 1 000 completion tokens. There is no cap on the number of schedules or a minimum interval for a scheduled question, so total cost is not bounded (open question 6). | Per firing: 1 router + at most 11 loop calls + 1 summary call; total spend: unknown | Model-call counts from worker logs; spend from the model provider's dashboard (no per-schedule breakdown today) |
| NFR-8 | Observability: the scheduler logs each cycle (schedule count) and each enqueue (kind, channel, cron, bot); the worker logs each run and each posted answer (chunk count, channel, thread). A firing that is lost (marker written, job never ran) leaves only these logs; there is no alert (open question 8). | Logs only, no metrics, no alerts | Read the scheduler and worker logs |
| NFR-9 | Privacy and retention: a schedule stores its cron, channel, question text and owner's Slack user ID until an admin removes it; there is no automatic expiry for scheduled questions. The conversation held for a scheduled thread (for follow-ups, FR-16) is kept 24 h and then dropped (`CLAUDE.md` Redis table). | Schedule: until removed; thread context: 24 h | Inspect the schedule store; the history key's TTL |
| NFR-10 | Capacity: not affected by a stated target. The scheduler reads every active schedule in one query per cycle and evaluates them one after another; there is no limit on how many exist and no figure for how many do. | No target set (open question 9) | n/a |

## 9. Success metrics

| Metric | Baseline | Target | By when | Source |
|---|---|---|---|---|
| Number of active scheduled questions per bot | unknown: no one has recorded it | (open) none set | (open) | A count query on the schedule store |
| Share of due firings that reach Slack within the polling interval | unknown: not measured; there is no instrument for it | (open) none set | (open) | Would need a comparison of scheduler enqueue logs and worker post logs |
| Firings lost or failed per month | unknown: no counter exists | (open) none set | (open) | Failed-job count in the job queue and worker error logs |

## 10. Dependencies, rollout and timeline

Depends on Slack (posting, and the bot token held per bot), the schedule store in Supabase, the shared Redis (job queue and the duplicate-firing guard), OpenAI (answer and summary) and Databricks (the data the question reads). The feature is released and in production use (the original design is dated 2026-09-12); a new schedule needs no deploy.

## 11. Risks

| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|
| A due time falls between two polling windows and is silently missed, because the interval is 180 s and a cycle takes slightly longer than the sleep (FR-7) | (open) unknown, not measured | M: one report missing | None today; see open question 4 | (open) scheduler owner |
| A retried job posts a second thread: the first message is posted before the work, so a failure after it (Slack error, summary or reply post) makes the retry post a new first message and run the agent again (FR-15) | (open) unknown | L to M: duplicate reports, extra model cost | None today | (open) |
| An invalid cron is stored (only the bot's instructions ask for 5 fields; the code does not check) and never fires, with only a log line | (open) unknown | L: a report never arrives | None in code | (open) |
| The `default` bot is removed or deactivated, and legacy schedules stop with no visible message | L | M | None today; the failed jobs show in the job queue | (open) |
| A scheduled question with a very short cadence, or very many schedules, raises model and warehouse cost without limit (NFR-7) | (open) unknown | M | None today | (open) |

## 12. Decisions

- D1: Schedules are managed by chatting with the bot, with no separate UI. Reason: self-service with no dashboard, ticket or deploy (RFC-001 overview). Alternatives: none recorded at the time.
- D2: Recurrence is a standard 5-field cron expression. Scheduled questions created through the bot are read in UTC. (The same store later gained a per-row time zone for PR reminders; question schedules keep the UTC default.) Alternatives: none recorded at the time.
- D3: Firing is by a polling loop with a "due within the last interval" check, and a short-lived marker to stop a second firing. Reason: tolerate the polling cadence without firing early or being permanently missed, and survive a restart (RFC-001 requirements). Alternatives: none recorded at the time (RFC-001 section 5 lists realistic ones, marked as not recorded).
- D4: A scheduled question runs through the exact same answering flow as an interactive one. Reason: no second, narrower code path to keep in step (RFC-001 requirements).
- D5: Each firing starts its own new thread, because a recurring report has no natural parent conversation; people follow up in that thread.
- D6: Schedules created before multi-bot support, which name no bot, keep running under the bot with id `default`. Reason: keep older schedules alive without asking anyone to migrate them.
- D7: Managing schedules is limited to the calling bot's own schedules plus legacy ones. Source: the code (list, update and remove filter on the calling bot); the original RFC's Discussions section named the earlier absence of this scoping as a gap to revisit.
- D8: A scheduled run has no requesting user, so it cannot use admin tools; the single exception is channel analysis, run as the schedule's owner. Source: the code (`UnattendedRun`) and RFC-006; the original RFC said such a run could use no personal-authorisation tool at all.

## 13. Open questions and assumptions

- (open) 1. Who is the product owner and who reviews this PRD? - owner: bot admins / engineering lead, needed by: not set
- (open) 2. Which success metrics matter and what are their targets (section 9)? - owner: product owner, needed by: not set
- (open) 3. Is it acceptable that firings due while the scheduler is down or the store is unreadable are never replayed (FR-7)? - owner: product owner
- (open) 4. Should the polling window be wider than the polling interval, or the scheduler record the last tick, so a due time cannot fall between two windows? Is the time from enqueue to first post worth a target? - owner: scheduler owner (engineering)
- (open) 5. Should adding or editing a schedule check that the cron parses, that the channel exists and that the bot is a member? Today only the agent skill text asks for 5 fields and the code stores the values as given. - owner: product owner with engineering
- (open) 6. Should scheduled questions get a minimum interval and a cap per bot or channel, as PR reminders have? - owner: product owner, with whoever pays for model and warehouse usage
- (open) 7. Should legacy schedules with no owning bot be given an owner and stop being manageable by every bot's admins (FR-6)? - owner: bot admins
- (open) 8. Should a lost or failed firing raise an alert or post in the channel (NFR-8)? Should a retry avoid starting a second thread (FR-15)? - owner: product owner with operators
- (open) 9. How many schedules should the scheduler support (NFR-10)? - owner: product owner
- (assumption) A1. Production Redis keeps its data across restarts as the repository's `docker-compose.yml` does (`--appendonly yes`); production compose lives in the separate `ansible-infra` repo. - confirm with: the owner of `ansible-infra`
- (assumption) A2. Two scheduled questions with the same cron, channel and question text, even for different bots, are not expected to exist; the duplicate-firing guard would let only one fire. - confirm with: bot admins

## 14. Revision log

| Date | Change | Findings or reason |
|---|---|---|
| 2026-12-07 | PRD written after the fact for the existing feature (retrofit to the PRD-first workflow). Requirements checked against `src/scheduler/`, `src/schedules/`, `src/worker/tasks.py` and `src/agent/`, not copied from the RFC. | The original design document had no PRD; it was written as an RFC with its own goals. Where it disagrees with the code, the code is followed (see RFC-001 Implementation notes). |
