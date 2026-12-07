# RFC-001: Scheduled reports: cron-based questions the bot asks itself and posts to Slack

*Cron-based automated questions the bot asks itself and posts to a Slack channel*

| | |
|---|---|
| Status | Implemented (was `ADOPTED`) |
| Authors | hung@100xteam.ai |
| Reviewers | n/a, implemented before the review process; reviewers are not recorded |
| Created | 2026-09-12 |
| Review deadline | n/a (implemented) |
| Serves | PRD-001 FR-1 to FR-16, NFR-1 to NFR-10 ([PRD-001](../prd/PRD-001-scheduled-reports.md)) |
| Depends on | none |
| Supersedes | none |
| Size | Standard |

Original header: Slack channel #data-nerd; PRD link was "none".

## 1. Summary

Admins need recurring Databricks reports without anyone re-asking the same question, and without a separate reporting tool. This RFC records the design that exists: a schedule (cron, channel, question) is stored per bot and managed by chatting with the bot, a polling process decides which schedules are due and enqueues a job for each at most once per due time, and the worker runs the normal agent flow and posts the result as a new Slack thread. The main trade-off is simplicity over delivery guarantees: the scheduler is a single polling loop with a window equal to its interval and a short-lived "already fired" marker, so a firing that falls into an outage is lost, not replayed.

## 2. Context

Scheduled reports let an admin configure the bot to ask itself a question on a recurring cadence and post the answer into a Slack channel. A schedule captures a recurrence (standard cron syntax), a destination channel and a question. A background process checks the schedules on a regular interval, and when one is due the bot runs its normal question-answering flow and posts the result as a new thread. Admins manage schedules the same way they ask any other question, by mentioning the bot and asking in natural language (for example "add a schedule for every weekday at 9am asking about failed jobs", or "remove schedule X"); there is no separate UI or command surface.

Business impact, from the original document:

- No one has to re-ask the same question every day or week: recurring reports (job failures, billing summaries) run themselves.
- Schedule management is self-service in the same chat interface as everything else: no dashboard, ticket or deploy to add, change or remove a recurring report.
- It works per bot: each bot's own admins manage that bot's schedules, and schedules run through whichever bot owns them, so different teams or workspaces do not share a scheduling surface.

Later features share the `schedules` table: PR reminders (`kind = 'pr_reminder'`, [RFC-004-pr-review-reminders.md](RFC-004-pr-review-reminders.md)), dataset syncs (`kind = 'dataset_sync'`) and channel analysis run as a schedule's owner ([RFC-006-channel-analysis.md](RFC-006-channel-analysis.md)) reuse its store and the scheduler loop. This RFC covers the `question` kind and the loop they share. Requirements: [PRD-001](../prd/PRD-001-scheduled-reports.md).

Constraints: three services share only a Redis queue ([architecture.md](../../.claude/rules/architecture.md) "Service Boundaries"): the scheduler must not run the agent or post to Slack, the worker owns Slack posting, and the receiver is not involved.

## 3. Goals and non-goals

### Goals

- Let a bot admin schedule any question the bot can already answer to repeat on a cron, posted to a chosen channel (PRD-001 FR-1 to FR-4, FR-12).
- Keep schedule management restricted to designated admins, with the authorisation the bot already applies elsewhere, and scoped to the calling bot (FR-5, FR-6, NFR-1).
- Run reliably: no missed firing beyond one polling cycle under normal operation, no duplicate firing for the same due time, and no crash of the loop on one bad schedule or a schedule-store failure (FR-7 to FR-9, NFR-3, NFR-5, NFR-6).
- Support several bots without requiring every schedule to declare an owner; older unowned schedules keep running (FR-14).
- Run a scheduled question through the exact same question-answering flow (same knowledge, same data access) as an interactive one, with no separate narrower path (FR-12).
- Post every firing as its own new thread, since a recurring report has no natural parent conversation (FR-10, FR-11, FR-16).
- Cron is standard 5-field syntax, evaluated in UTC for a scheduled question; an invalid expression is skipped and logged (FR-1, FR-9).
- The dedup survives a process restart, not only memory (FR-8, NFR-5).

### Non-goals

- A UI or command syntax for schedules (PRD-001 D1).
- Replaying firings missed while the scheduler was down or the store unreadable (PRD-001 FR-7); a missed due time stays missed.
- Time zones for a scheduled question: the cron is UTC. (A per-row time zone exists for the other job kinds that share the table; see 4.3.)
- Validating a schedule's cron, minimum interval or channel when it is added (PRD-001 open question 5).
- A cost cap or quota on scheduled questions (PRD-001 open question 6).

## 4. Proposal

### 4.1 Overview

An admin asks the bot, in a Slack mention, to add, list, update or remove a schedule. The worker's agent loop calls one of four tools, which check the admin list and read or write the `schedules` table for the calling bot. A separate scheduler process wakes every `SCHEDULER_INTERVAL` seconds, loads every active schedule across all bots, decides whether each is due and not yet fired, records the firing in Redis and enqueues an RQ job. A worker runs `process_scheduled_question`, which posts the question as a new thread, runs the agent flow with no requesting user, summarises the answer, edits the thread's first message with the summary and posts the full answer beneath it.

```mermaid
sequenceDiagram
    participant Admin
    participant Slack
    participant Bot as bot backend
    participant Database
    participant Scheduler as scheduling process

    Admin->>Slack: mentions bot, asks to add a schedule
    Slack->>Bot: forwards the message
    Bot->>Bot: checks admin is authorized to manage schedules
    Bot->>Database: saves the new schedule
    Bot->>Slack: confirms the schedule was created

    loop on a regular interval
        Scheduler->>Database: loads all active schedules, across every bot
        loop for each schedule
            Scheduler->>Scheduler: checks whether it is due right now
            Scheduler->>Scheduler: checks it has not already fired for this due time
            alt due and not already fired
                Scheduler->>Scheduler: records that this due time has now fired
                Scheduler->>Bot: triggers the scheduled question
                Bot->>Slack: posts the question as a new thread
                Bot->>Bot: answers the question, then summarizes it
                Bot->>Slack: updates the thread with the summary, posts the full answer as a reply
            end
        end
    end
```

### 4.2 Components and data flow

**Schedule management** (serves FR-1 to FR-6, NFR-1).

- Listing, adding, updating and removing schedules are handled like any other question the bot understands: an admin asks in plain language and the model calls `list_schedules`, `add_schedule`, `update_schedule` or `remove_schedule` (`category="schedule"`, schemas in `AgentConfigs.TOOLS`). The agent skill `09_schedules.md` tells the model to validate the 5 fields before calling and to treat "pause" or "disable" as remove.
- Only users on the bot's `admin_users` list can perform these actions: `dispatch_tool` refuses everyone else, including a scheduled run (which has no user), with the fixed text "You are not authorized to manage schedules." and no partial result.
- Every operation is scoped to the calling bot. `list_schedules` shows active schedules of the bot plus legacy rows with `bot_id IS NULL`. `update_schedule` and `remove_schedule` match on `id` and (`bot_id` = caller or `bot_id IS NULL`); `update_schedule` additionally matches only `kind = 'question'`, so it cannot change a PR reminder or a dataset sync, and an update that changes nothing is a no-op. `remove_schedule` deletes a row of any kind that matches (a hard delete). A legacy row is manageable by the admins of every bot.
- `add_schedule` and `update_schedule` record the acting admin as `run_as`, the Slack user whose access a scheduled channel analysis runs with. An update that changes a field makes the editor the owner; one with no field to change does not.

**Firing logic** (FR-7 to FR-9, NFR-3, NFR-5; `src/scheduler/app.py`).

- A single process polls every `Configs.SCHEDULER_INTERVAL` seconds (default 180, also set to 180 in `docker-compose.yml`) and, each cycle, loads every active schedule across every bot in one query. A failure of that query is logged and the loop sleeps a full interval and tries again.
- For each schedule it reads the cron in the row's time zone (`schedules.timezone`, default `UTC`; scheduled questions are created without one, so they are UTC), takes the most recent expected firing time before now and checks, in UTC elapsed time, that it was no more than one polling interval ago. A schedule can therefore only be caught by the cycle immediately following its due time, not by a later one. A malformed cron or unknown time zone is logged as a warning and the schedule is skipped.
- Duplicate guard: before enqueueing, the process writes `scheduler:last_fired:{sha256[:16]}` to Redis with the current UTC time and a 24-hour expiry; a schedule is skipped if that key holds a time at or after its current due time. For a `question` row the key is the hash of `"{cron}:{channel}:{question}"` (it must not change: existing schedules would fire twice on deploy); for `pr_reminder` and `dataset_sync` rows it is the hash of `"{kind}:{id}:{cron}"`.
- The marker is written before the job is enqueued, so a failure between the two loses that firing (at most once, never twice).
- A schedule's bot is `bot_id`, or `"default"` when the row has none. The default fallback only works if a bot with that exact id exists and is active.

**Enqueue** (FR-14, FR-15, NFR-4). A `question` row is enqueued as `worker.tasks.process_scheduled_question(channel, question, bot_id, run_as)` with `job_timeout=600` and `retry=Retry(max=3, interval=[10, 30, 60])`. The other kinds are enqueued as their own jobs without retries (not covered here).

**Posting the result** (FR-10 to FR-13, FR-16; `worker/tasks.py::process_scheduled_question`). When a schedule fires:

1. The worker loads the bot (`bot_repository().get_by_id(bot_id)`, active bots only) and posts `*Scheduled question:* _<question>_` as a new top-level message under the bot's name. This reserves the thread; its timestamp is the history key, so a person can reply in that thread later and the bot has the report as context.
2. It calls `run_agent` with no `user_id`, with `UnattendedRun({"channel_analysis"}, run_as)`. This is the normal skill routing, tools and data access (FR-12), except that admin-only tool categories other than `channel_analysis` are refused for a run with no user, and channel-analysis tools run as the `run_as` admin, re-checked as an admin (and a member, for a private channel) on every run; a row with no `run_as` is refused. After channel content was read, only read-only tools remain ([architecture.md](../../.claude/rules/architecture.md) "Agent Loop Invariants"). It then calls `summarize_answer` (a short, light-hearted, mrkdwn teaser, at most 1 000 completion tokens; falls back to the full answer if summarising fails), in the voice of the character that was picked, if any.
3. If the agent step raises, the answer and summary both become "Sorry, I ran into an error while processing the scheduled question." and no character is used.
4. The first message is edited to `*Scheduled question:* _<question>_` plus the summary. The full answer is split into chunks of at most 3 000 characters (`slack.split_message`) and posted as replies in the thread, under the character's name and icon if one applies, else as the bot. The job returns the timestamp of the last reply.

### 4.3 Interfaces and data model

The `schedules` table (the original columns plus those added by later migrations). Original V1 plus V9 (`kind`, `status`, `config`), V12 (`timezone`) and V16 (`run_as`):

```mermaid
erDiagram
    bots ||--o{ schedules : "owned by (not enforced)"

    schedules {
        uuid id PK
        text bot_id "nullable, unowned means legacy/shared"
        text cron "recurrence, 5 fields, read in `timezone`"
        text channel "destination Slack channel"
        text question "the question asked on each firing (a generated label for other kinds)"
        text kind "question | pr_reminder | dataset_sync, default question"
        text status "active | completed | expired, the scheduler loads only active"
        jsonb config "settings of a reminder or sync; empty for a question"
        text timezone "IANA name the cron is read in, default UTC"
        text run_as "Slack user whose access a scheduled channel analysis runs with, nullable"
        timestamp created_at
        timestamp updated_at
    }
```

| Field | Description |
| --- | --- |
| id | Unique identifier for the schedule |
| bot_id | The bot that owns this schedule; may be empty for schedules created before multi-bot support, which run under the bot with id `default` instead |
| cron | The recurrence expression (5 fields), read in `timezone` |
| channel | The Slack channel the scheduled question posts into |
| question | The question text sent on each firing |
| kind | Which job the scheduler enqueues for the row; this RFC covers `question` |
| status | `active`, or an ended value for the other kinds; a question schedule stays `active` until removed |
| config | Settings of a PR reminder or dataset sync; empty for a question |
| timezone | IANA zone the cron is written in; `UTC` for every scheduled question (the tool has no way to set another) |
| run_as | The admin whose access the schedule's channel analysis runs with: the admin who created or last edited it; null for schedules that predate V16, which may not read channels |
| created_at / updated_at | Standard record timestamps |

The bot relationship is not enforced by the database: nothing prevents a schedule from pointing at a bot identity that does not exist.

External systems touched:

- **Slack**: posting the initial thread, updating it with the summary, and posting the full answer as a reply.
- **Redis**: the RQ queue (`slack_events`) and the `scheduler:last_fired:{hash}` marker, which holds no durable history; if it were cleared, an in-progress firing window could double-fire before the next due time.
- **Supabase**: the `schedules` and `bots` tables.
- **OpenAI and Databricks**: through the normal agent flow, router, tool loop and summary.

Job contract: `worker.tasks.process_scheduled_question(channel, question, bot_id, run_as=None, **kwargs)`.

### 4.4 Failure behaviour

| Failure | What happens | What the user sees | Recovery |
|---|---|---|---|
| Supabase unreadable at the scheduler | The cycle logs the error and sleeps a full interval | Nothing posts that cycle; a due time that passes meanwhile is not replayed | Next cycle (FR-9, FR-7) |
| Malformed cron or unknown time zone | Warning logged, that schedule skipped each cycle | The report never arrives | An admin updates or removes it |
| Redis unavailable at the scheduler | The Redis read, write or enqueue raises outside the loop's handler, the process exits | Nothing posts meanwhile | The container restarts it (`restart: unless-stopped`) |
| Failure between writing the marker and enqueueing | The firing is marked fired but never queued | That report is missing | Next due time |
| Scheduler stopped across a due time | No catch-up on restart | That report is missing | Next due time |
| Same due time seen twice | The marker holds a time at or after the due time, no second job | One thread | n/a (FR-8) |
| Bot not found or inactive (including the `default` bot of a legacy schedule) | `get_by_id` raises before anything is posted; the job is retried per its policy, then fails | Nothing | Reactivate the bot or recreate the schedule; the failed job shows in the RQ failed registry |
| Slack refuses the first post, or a later post or edit fails | The job raises; RQ retries after 10 s, 30 s, 60 s; each retry posts a new first message and runs the agent again | Possibly more than one thread for one firing; after the retries are used, nothing further | None automatic |
| Agent, OpenAI or Databricks error in the answering step | Caught in the task; no retry | The thread shows the apology message (FR-11) | Next due time |
| Summary call fails | `summarize_answer` falls back to the full answer | The first message holds the full answer, the reply repeats it | n/a |
| Run exceeds 600 s | RQ stops the job | The first message stays at the bare question, no answer | Retried per the retry policy |
| Schedule with no `run_as` asks to read a channel | The tool refuses | The answer says it has no recorded owner and to schedule it again | An admin edits or recreates the schedule |

### 4.5 Layer placement, service boundaries and composition roots

- `schedules/` is a migrated feature ([layered-architecture.md](../../.claude/rules/layered-architecture.md)): `core/` has the `Schedule` model, the `ScheduleRepository` port and `is_same_reminder`; `infra/supabase_schedules.py` is the adapter; `presentation/tools.py` holds the four tool handlers, which call the port directly (plain CRUD, so no separate use case). The admin check is made in `agent/dispatch.py` before the handler runs.
- `scheduler/app.py` is service glue but also holds the due-time and dedup rules (`_should_fire`, `_schedule_key`); they have not been moved into a `core/` module. Its composition root is `scheduler/wiring.py` (`schedule_repository()`).
- `worker/tasks.py::process_scheduled_question` is the thin RQ task; it loads the bot and calls `agent.agent`. The worker's composition root is `worker/wiring.py`. The receiver is not involved.
- The scheduler only evaluates cron schedules and enqueues jobs: it never runs the agent or posts to Slack.

### 4.6 Stable contracts and configs

- RQ job path `worker.tasks.process_scheduled_question` and its keyword arguments are strings in jobs already queued; they must not be renamed.
- The dedup key for a question schedule is `"{cron}:{channel}:{question}"` hashed (a test fixes it).
- The `scheduler:last_fired:{sha256[:16]}` Redis key pattern is listed in [architecture.md](../../.claude/rules/architecture.md); the 24-hour expiry is fixed in `scheduler/app.py`.
- Env var: `SCHEDULER_INTERVAL` (`common/configs.py`, default 180). No other per-feature env vars; the job timeout (600) and the retry plan (3 at 10/30/60 s) are literals in the scheduler's enqueue call.

## 5. Alternatives considered

The original document recorded no alternatives. The options below are reconstructed from the shape of the code; they were **not recorded at the time** and are not a record of what was weighed.

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: polling loop, "due within the last interval" check, Redis marker, RQ job (as built) | One process loads all active schedules every interval, decides due-ness with a cron library, records a marker, enqueues a worker job | No new infrastructure beyond the Redis and Supabase the stack already has; schedules take effect with no deploy; one place to see all schedules across bots | A due time can be missed if the process is down, the store is unreadable or the cycle runs long; no replay; marker-before-enqueue loses a firing on failure between the two; Redis loss can allow a second firing | Chosen: simplest design that fits the existing queue and needs no scheduler infrastructure |
| B: store the last-fired time in the `schedules` row instead of Redis | The scheduler updates a column in the same database as the schedule, atomically with deciding to fire | Survives a Redis wipe; could support catch-up after downtime; removes the key collision between schedules with equal content | A write on every firing; a new column and migration; the marker and enqueue are still two systems | Not recorded at the time; not built |
| C: a queue-native scheduler (for example RQ's own scheduling) or an external scheduler such as a container cron | The queue or the platform triggers the job at the due time | Fewer moving parts of our own; more precise firing | Schedules are data that admins edit at runtime from Slack, so jobs would have to be created and removed from the same tool calls; per-bot ownership and the timezone rules would move into a second system | Not recorded at the time; not built |
| D: use Slack's own scheduled-message feature | Slack posts a message at a future time | No scheduler process | Slack cannot run the agent at the due time, so the answer would be stale text or absent; the feature posts a fixed message only | Not recorded at the time; cannot satisfy FR-12 |
| E: do nothing (people re-ask by hand) | No feature | No work | The problem in PRD-001 section 1 remains | Rejected by the goal of the feature |

## 6. Cross-cutting concerns

| Concern | Impact and handling |
|---|---|
| Security | Management is limited to `admin_users` of the calling bot (`dispatch_tool`), and scoped to the bot's rows plus legacy ones; the legacy rows are open to every bot's admins (known gap, PRD-001 open question 7). A scheduled run has no user, so every admin-only tool category except `channel_analysis` is refused; channel analysis runs as `run_as`, re-checked as an admin and, for a private channel, as a member on every run, and after channel content is read only read-only tools remain, so a post in a channel cannot make a scheduled run remove a schedule or add a character. Secrets (bot token, signing secret) are in Supabase Vault and are not part of this feature. |
| Privacy and compliance | The row stores cron, channel, question text and the owner's Slack user id until it is removed; no automatic expiry. Answers, which may contain query results (at most 200 rows per query), are posted into the channel the admin named; the code does not check who is in that channel or that it exists. The thread's conversation context is kept 24 hours. No regional rule is recorded. |
| Reliability | Single scheduler process; a restart loses nothing but the due times inside the gap; no replay; at most once per due time. A cycle that takes longer than the polling interval can let a due time fall between two windows (window equals interval). Job retries (3, at 10/30/60 s) can produce more than one thread for one firing. Table in 4.4. |
| Observability | The scheduler logs "Scanning N schedule(s)" each cycle, "Enqueued <kind> channel=... cron=... bot_id=..." for each enqueue, and warnings for a bad cron or time zone; the worker logs each run, each answer posted (chunks, channel, thread) and agent errors. No metrics or alerts, nobody is paged on a lost firing. |
| Performance and capacity | One query per cycle for all active schedules, evaluated sequentially; a job runs for up to 600 s on one of `WORKER_COUNT` workers (default 2); no limit on the number of schedules and no load test is recorded. |
| Cost | Each firing costs one router call, up to 10 tool-loop model calls (plus one when the limit is hit) and one summary call, plus any warehouse queries. There is no minimum interval or per-bot cap for scheduled questions (PR reminders have both), so cost scales with the number and cadence of schedules. |
| Compatibility | The `schedules` columns beyond V1 have defaults, so older rows keep working; the job path, its arguments and the dedup key are stable (4.6). Legacy rows with `bot_id` null still run under `default`. |

## 7. Migration and rollout

The feature is released and in production. History of the schema (each a migration applied before the image that reads it, since every `schedules` query selects every column and an unmigrated database fails each tick):

1. `V1__multi_bot.sql` created `bots` and `schedules`.
2. `V9__schedules_pr_reminders.sql` added `kind`, `status`, `config` with defaults that keep existing rows live questions.
3. `V12__schedules_timezone.sql` added `timezone` (default `UTC`).
4. `V16__schedules_run_as.sql` added `run_as`.

Rollout for a new schedule: none. An admin adds it conversationally and the scheduler picks it up on its next cycle.

Rollout for a code change to this area: apply the migration first (Flyway runs on merge to `master`), then roll the image (tag workflow in CLAUDE.md "Deployment"); the scheduler and the worker both read the table, so deploy them from the same image. Keep the job path, its arguments and the dedup key unchanged so jobs in the queue and recorded markers stay valid.

Rollback: re-deploy the previous image tag. The migrations are additive columns with defaults and the old code ignores them, so no rollback of the database is needed. The points after which rollback is not possible: removing a schedule is a hard delete (re-adding it creates a new id), and changing the dedup key format would make every existing schedule fire twice once; revert the image to undo the second, not the first.

## 8. Acceptance criteria

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | Given a bot admin, when they ask the bot to add a schedule with a 5-field cron, a channel ID and a question, then the bot replies with a schedule id, the schedule appears in a later list with the admin as owner and timezone `UTC`, and it fires at its next due time with no restart or deploy. | PRD-001 FR-1 |
| AC-2 | Given an admin of bot A, one schedule of A, one legacy schedule with no bot and one of bot B, when they ask to list, then the reply is a table of id, cron, timezone, channel, owner and question with A's and the legacy one only; with none, the reply is "No schedules configured." | PRD-001 FR-2, FR-6 |
| AC-3 | Given an admin of bot A, when they update the cron of A's question schedule, then the next list shows the new cron and the admin as owner; when they update B's schedule, a PR reminder or give no field to change, then nothing changes and the reply says not found or nothing to update. | PRD-001 FR-3, FR-6 |
| AC-4 | Given an admin of bot A, when they remove A's schedule, then it is gone from the list and never fires again; when they remove B's schedule, then the reply says not found and B's schedule keeps firing. | PRD-001 FR-4, FR-6 |
| AC-5 | Given a user who is not in the bot's admin list, when they ask to list, add, update or remove a schedule, then the reply is "You are not authorized to manage schedules." and no schedule is shown, created, changed or removed. | PRD-001 FR-5, NFR-1 |
| AC-6 | Given an active schedule with cron `0 9 * * 1-5` and a running scheduler, when 09:00 UTC on a weekday passes, then within 180 s of 09:00 (the default interval) the scheduler log shows "Enqueued question channel=... cron='0 9 * * 1-5' ..." and a new thread appears in the channel. | PRD-001 FR-1, FR-7, NFR-3, NFR-8 |
| AC-7 | Given a schedule already enqueued for its 09:00 due time, when the scheduler checks again before 09:03 or is restarted, then no second thread is posted for 09:00; and given the scheduler was stopped across 09:00 and restarted at 09:10, then no 09:00 thread is posted. | PRD-001 FR-7, FR-8, NFR-5 |
| AC-8 | Given one schedule with a malformed cron and one valid schedule due in the same cycle, then the valid one posts and a warning is logged for the other; given the schedule store cannot be read in a cycle, then the scheduler stays up, logs an error and posts normally in the next cycle. | PRD-001 FR-9, NFR-6 |
| AC-9 | Given a due schedule, when it fires, then a new top-level message "Scheduled question: _<question>_" is posted, is then edited to add a short summary, and the full answer is posted as replies in that thread, none longer than 3 000 characters; with a character in effect the replies carry its name and icon. | PRD-001 FR-10 |
| AC-10 | Given the answering step errors (for example OpenAI is unreachable), when the schedule fires, then the thread's first message shows the question with "Sorry, I ran into an error while processing the scheduled question." and one reply carries the same text. | PRD-001 FR-11, NFR-6 |
| AC-11 | Given a scheduled question whose agent tries to add a schedule, remove one or request data access, then each tool answers that it is not authorized; given a scheduled channel read whose owner is no longer an admin or no longer in the private channel, or whose schedule has no owner, then the read is refused and the answer says so. | PRD-001 FR-13, NFR-2 |
| AC-12 | Given a schedule owned by bot A, then its thread is posted with bot A's identity; given a legacy schedule and an active bot `default`, then it posts under `default`; given no active bot `default`, then nothing is posted. | PRD-001 FR-14 |
| AC-13 | Given Slack refuses the first post of a firing, then the job is attempted again after 10 s, 30 s and 60 s and is then given up; given a run that goes past 600 s, then the worker stops it. | PRD-001 FR-15, NFR-4, NFR-6 |
| AC-14 | Given a posted scheduled thread, when a user replies in it mentioning the bot with a follow-up that refers to the report, then the bot answers in that thread using the report as context. | PRD-001 FR-16 |
| AC-15 | Given the same question asked as a mention and scheduled, when each is answered, then both can run the same database queries and tools (the scheduled run limited only as in AC-11) and the scheduled answer carries a data result like the interactive one. | PRD-001 FR-12 |

Not covered by an acceptance criterion: NFR-7 (cost per use: no target), NFR-9 (retention: no automatic action to observe), NFR-10 (capacity: PRD sets no target).

Release checklist (needs a person or another machine):

- [ ] Confirm production Redis keeps its data across restarts (PRD-001 assumption A1) - owner: owner of `ansible-infra`

## 9. Risks and open questions

The five items under "Discussions" in the original document, with their status against today's code, then the ones the retrofit added.

| Item | Type | Owner | Needed by |
|---|---|---|---|
| Original discussion 1 (list/update/remove not scoped to the creating bot): resolved in code for bot-owned schedules; legacy schedules with no bot are still manageable by the admins of every bot (PRD-001 open question 7) | open | bot admins | not set |
| Original discussion 2: the `default` bot fallback for legacy schedules silently stops working if that bot is removed or deactivated, with no alert; the failed job shows only in the RQ failed registry | risk | engineering lead | not set |
| Original discussion 3: bot ownership is not a database constraint, so a stale `bot_id` is found only when the schedule is due | risk | engineering lead | not set |
| Original discussion 4: the dedup key is the content (cron, channel, question) and not the id or bot, so two question schedules with equal content, in the same or different bots, suppress each other. PR reminders and dataset syncs are keyed by id | risk | engineering lead | not set |
| Original discussion 5: a scheduled run has no user, so it cannot trigger anything needing personal authorisation. Changed: channel analysis now runs as the schedule's `run_as` admin (see 4.2); every other admin-only tool stays refused | resolved | n/a | n/a |
| The polling window equals the polling interval and the loop sleeps after working, so a cycle that runs longer than the interval can let a due time fall between two windows and be missed (PRD-001 open question 4) | risk | scheduler owner | not set |
| A retry posts a new first message and re-runs the agent, so one firing can yield several threads and repeated model cost (PRD-001 open question 8) | risk | engineering lead | not set |
| `add_schedule` and `update_schedule` do not validate the cron, the channel or that the bot is a member; only the agent skill asks for 5 fields, so a bad cron silently never fires (PRD-001 open question 5) | open | product owner with engineering | not set |
| No minimum interval or cap for scheduled questions (PRD-001 open question 6) | open | product owner | not set |
| A Redis outage makes the scheduler process exit instead of retrying (the loop only catches a failure reading schedules) | risk | scheduler owner | not set |
| Reviewers and deciders were not recorded for this RFC | open | engineering lead | not set |

## 10. Decision

- Outcome: Accepted (the original status was `ADOPTED`; it is implemented)
- Date: 2026-09-12 (the date in the original header)
- Approved by: not recorded (this RFC was written after the feature shipped; see Revision log)
- Deciders: not recorded
- Rationale: the document records none beyond the goals in sections 2 and 3: a single polling loop with a deduplication marker is the simplest way to run admin-edited schedules through the existing queue and agent. No alternatives were recorded at the time (section 5).
- Dissent: none recorded
- PRD requirements updated: none (PRD-001 was written afterwards from this design and the code)

## 11. Implementation notes

Deviations between the original document and the code, corrected on 2026-12-07 by the retrofit (each is a fix of this document to match the code, not a change to the code):

1. Recurrence "evaluated in UTC": the scheduler reads each cron in the row's `timezone` column (V12, default `UTC`). Scheduled questions have no way to set it, so they are UTC. Reason: the column was added for PR reminders.
2. "Update and remove operate on the id only; any admin of any bot can modify any schedule": list, update and remove all filter on the calling bot or `bot_id IS NULL`, and update only edits `kind = 'question'`. Reason: scoping was added after the document; `architecture.md` already states it.
3. The schema listed only `id`, `bot_id`, `cron`, `channel`, `question` and the timestamps: the table also has `kind`, `status`, `config` (V9), `timezone` (V12) and `run_as` (V16). The ER diagram and field table now show them.
4. "A scheduled question runs without an attached user identity, so only read-oriented questions are answerable": the run has no user, but it is given `UnattendedRun({"channel_analysis"}, run_as)` and may read channels as the schedule's owner (V16, [RFC-006-channel-analysis.md](RFC-006-channel-analysis.md)); all other admin tools are refused. `execute_query` is available.
5. "Loads all configured schedules": it loads only `status = 'active'` rows, of every kind; the loop enqueues `process_pr_reminder` and `process_dataset_sync` for those kinds.
6. "The double-fire guard is keyed off the schedule's content": true only for `question` rows; reminders and syncs are keyed by `{kind}:{id}:{cron}`. Neither key includes the bot or time zone.
7. The document did not describe the job's limits: `job_timeout=600` and `Retry(max=3, interval=[10, 30, 60])` are now in 4.2 and 4.4 (the timeout was raised from 120 for channel analysis).
8. "A transient failure reading schedules must not crash the polling loop": true for the schedule read only. A Redis error in the due check, the marker write or the enqueue is not caught and ends the process (restarted by the container policy). Recorded in 4.4 and section 9.
9. "No missed firings beyond one polling cycle": this is the target, not a guarantee. There is no catch-up, and the window equals the interval (4.4, section 9).
10. The marker is written before the enqueue (at most once), and the failure paths of the worker task (agent error message, summary fallback, character voice, retries creating more than one thread) were not described. They are in 4.2 and 4.4.
11. Code comment, not changed: `scheduler/app.py::_enqueue` says the `"default"` fallback is the "env-var bot"; per-bot configuration lives in the `bots` table, and the fallback is the active bot with id `default` (`get_by_id`).

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-07 | Retrofit to the PRD-first workflow: renumbered as RFC-001, re-templated, linked to PRD-001, added alternatives, cross-cutting concerns, acceptance criteria and implementation notes; technical content kept and corrected against the code | PRD-first workflow adopted ([planning-docs.md](../../.claude/rules/planning-docs.md)) |
