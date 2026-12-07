# PRD-006: Channel analysis

| | |
|---|---|
| Status | Approved |
| Owner | not recorded (the old RFC names no product owner; its git author is `hungwnguyen`) |
| Reviewers | n/a, written after implementation as a retrofit; reviewers are not recorded |
| Last updated | 2026-12-07 |
| Related | RFC: [RFC-006](../rfc/RFC-006-channel-analysis.md). Prior PRD: PRD-001 ([PRD-001-scheduled-reports.md](PRD-001-scheduled-reports.md), scheduled questions: a recurring channel report is one) |

## 1. Overview

Admins of the data team want to learn things from what a Slack channel holds over the last weeks: which tables an ingestion report flagged as empty, which jobs failed most in an alert channel, what clients keep complaining about. Many of these posts come from bots, with their content in blocks, attachments and attached files (CSV, PDF, Excel), so a person cannot answer by scrolling and a general chat model reading raw pages drifts on counts. Today a Claude bot is used for this (context from the old RFC: its own example run took about three minutes; this is a recorded claim, not a measured baseline). This product lets a bot admin ask the Slack bot the same question, in a thread or on a schedule, and get an answer that says what window and how many messages it covers, with exact counts where the question needs them. It must do this without ever reading a channel the requester may not see, and without letting text posted in a channel steer the bot into changing anything.

## 2. Product type and size

- Type: service or API (a Slack bot capability, three of whose behaviours are agent tools).
- Size: medium (many requirements, but one user type, no new UI, and the feature is already built; this PRD describes what the code does today).
- Skipped sections: none. Section 10 (timeline) is reduced to the rollout order, because the feature is already implemented; the retrofit date is in the revision log.

## 3. Goals and non-goals

### Goals

- G1: A bot admin gets insights from one channel over a period of up to 30 days, in a Slack thread, with the answer stating the window, the number of messages read and whether the whole window was covered.
- G2: No channel is read for someone who may not see it, and no channel the bot cannot read is pretended to be readable: both the bot and the requester must have access, and the admin is told exactly what to fix when one does not.
- G3: Content inside files attached to messages (CSV, text, HTML, PDF, Excel) can be used when a question needs it.
- G4: Counts over more messages than one request can read are exact, and the answer says what was left out.
- G5: The same question can run on a schedule and post its answer, with access checked against the admin who owns the schedule on every run.
- G6: Text written in a channel or file can never make the agent take an action that changes something (a schedule, a character, a data change).

### Non-goals

- Searching across channels or the whole workspace (it would need a user token; it was ruled out when the feature was designed).
- Reading direct messages and group direct messages.
- Reading images, scanned PDFs with no text layer, Word or PowerPoint files: the bot says the file exists and that it cannot read it.
- Joining channels on its own: the bot has to be invited.
- Running calculations in a sandbox: counts come from reading the messages, or from the analysis tool's records.
- Looking back more than 30 days.
- Warning when a private channel's summary is posted in a public channel (decision D13).
- Reusing extracted results between analyses (not built; see section 13).

## 4. Scope

| In this release | Out of this release |
|---|---|
| Access check for the bot and the requester before reading | Cross-channel search, DMs |
| Reading a channel window (up to 30 days), with a text filter, thread replies and paging | A window older than 30 days (a single thread may be older: FR-8) |
| Reading one thread, including its files | Images, scanned PDFs, Word, PowerPoint |
| Reading attached files: CSV, TSV, text, JSON, logs, HTML, PDF with a text layer, Excel `.xlsx` | Files over 5 MB |
| Exact counts over many messages and files (analysis tool) | Reusing extraction results between calls; a cost budget |
| Scheduled recurring analysis run as the admin who owns the schedule | A scheduled run for a schedule that has no recorded owner |
| Read-only tools only after channel content was read; channel scope after that | Letting channel text trigger any change |

## 5. Users

- **Bot admin** (a Slack user listed in the bot's admin list): the only person who may use this feature. They ask in a thread what they want to know about a channel, and follow up in the same thread. Blocked today by scrolling, by reports that hide their content in attachments, and by counting by hand.
- **Scheduled run acting as an admin** (not a person present): a recurring question whose owner is the admin who last created or edited the schedule. It reads channels with that admin's access, checked again every time it runs.
- **Non-admin Slack user**: may mention the bot but is refused these capabilities.
- **Channel member** (of a private channel): a requester who is not one is refused; membership decides what an admin may read, not their admin status.
- **Workspace admin of the Slack app** (a supporting role, not a user of the feature): adds the Slack permissions the feature needs and reinstalls the app, when the bot tells an admin a permission is missing.

## 6. User journeys

1. Ad hoc question: an admin asks in a thread, "go through the posts about one tenant in the ingestion report channel for the last 30 days, flag the emptiest tables" → the bot checks access, reads the pages, and answers with counts, the window in UTC and how many posts it read → the admin asks "same for another tenant" and the bot reads again with the new filter. Failure: the bot is not in the channel, so it says so and tells the admin to invite it; no analysis is attempted.
2. Investigate an attachment: an admin asks about "the attachment" or pastes a Slack file link in a thread → the bot reads the thread (or the file the link names), opens the file, and says what it contains and what looks wrong, with numbers. Failure: the file is over the size limit or has no text; the bot says so with the reason.
3. Exact counts over a busy channel: an admin asks which tables stopped appearing in a month of reports → the bot describes the records it needs, a cheaper model extracts them, code counts them, and the answer gives counts per group with links to evidence. Failure: some parts of the window could not be extracted; the answer names those time ranges and says they are not in the numbers, and offers a narrower window.
4. Recurring report: an admin asks for a weekly digest of a channel → the bot checks access, then schedules a self-contained question → each run posts its answer in the schedule's channel. Failure: the owner is no longer an admin or can no longer see a private channel, or the bot was removed; the posted report says why instead of an analysis.
5. Private channel without membership: an admin who is not in a private channel asks for it to be read → the bot refuses and tells them to ask a member or join the channel. Failure: not applicable; the refusal is the outcome.

## 7. Functional requirements

Priority is MoSCoW. Requirements name who acts; "the bot" is the Slack bot.

| ID | Requirement | Priority | Goal | Acceptance criteria |
|---|---|---|---|---|
| FR-1 | Only a bot admin may use the channel tools (check, read messages, read file, analyze). A user who is not an admin gets a refusal and nothing is read. | Must | G2 | Given a user not in the bot's admin list, when they ask the bot to read a channel, then the bot replies that they are not authorized and returns no message text. |
| FR-2 | The bot offers an access check for a channel that reads no messages and tells a bot admin every problem found, each with its fix: channel not found (a private channel the bot is not in looks the same), direct message, archived, bot not a member, a missing Slack permission (named), a private channel the requester is not in, and, as a warning only, no permission to read files. | Must | G2 | Given a channel the bot is not in, when an admin runs the check, then the reply lists "not a member" with how to invite the bot, and lists every other problem found in the same reply. Given a missing permission, then the reply names it. |
| FR-3 | Every read of messages or files enforces the same access rules, whether or not the check was run first. A bot admin may read a public channel the bot is in; a private channel only if the bot is a member and the requesting admin is a member. A requester whose membership cannot be confirmed is refused. | Must | G2 | Given a private channel the requesting admin is not in, when the agent reads it without having run the check, then the read is refused with the private-channel message and no message text is returned. |
| FR-4 | A bot admin can read the messages of one channel for a window that ends now or some days ago and is at most 30 days long counting back from now, with an optional filter of up to 5 terms (a message matches if any appears in its text, author, file names or replies) and thread replies read by default. | Must | G1 | Given a window of 7 days ending 7 days ago with two filter terms, when read, then only messages in that window containing a term are returned. Given a request reaching further than 30 days, then it is refused and the reply names the 30-day limit. |
| FR-5 | A long window is read in pages, newest first. Each page says how many messages it holds and either that the window is finished or how to continue; every page of one window has the same bounds however long the paging takes, and a continuation value that is malformed or that reaches further back than a window may is refused. | Must | G1 | Given a window with more messages than one page holds, when the bot reads it, then the page ends with a continuation value, passing it returns the next page of the same window, and the last page says the window is finished. |
| FR-6 | Messages posted by bots (content in blocks and attachments) are shown as readable text with their time in UTC, author, a link to the message, reactions, reply count, attached files (name, type, size) and replies. | Must | G1 | Given a bot report whose text is empty and whose content is in blocks and an attachment, when read, then the result shows that content as text with its time, author and link. |
| FR-7 | The answer to the admin states the window, how many messages were read, and whether the whole window was covered; when the bot stops early it says plainly which part was covered and offers a narrower filter or window. The tool results always carry these facts; the wording of the final answer follows the agent's skill text and is not enforced in code. | Must | G1 | Given a read that stops before the window ends, when the bot answers, then the answer says it covered only part of the window, from when to when. Given a finished read, then the answer gives the window in UTC and the number of messages read. |
| FR-8 | A bot admin can read one thread by its first message, however old, with the first message's files and its replies (up to a cap of replies), under the same access rules. The request's own channel and thread are known to the bot, so "this thread" or "the attachment" needs no channel ID. | Should | G1, G3 | Given a thread older than 30 days in a channel the admin may read, when the admin asks about "the attachment" in that thread, then the bot returns the first message with its file listed and its replies. |
| FR-9 | A bot admin can have the bot read the text of a file attached to a message, in pages: CSV, TSV, text, JSON, logs, HTML, PDF that has a text layer, and Excel `.xlsx`, up to 5 MB. A file of another kind, a PDF without text, or a file over the limit is refused with the reason. | Must | G3 | Given a 4 MB `.xlsx` file, when read, then its sheets come back as text, a page at a time. Given a 6 MB file or a scanned PDF, then the reply gives the reason and the size or type. |
| FR-10 | A file is read only through the channel it was shared in, and only after the channel's access rules pass. A file ID from another channel is refused. | Must | G2 | Given a file ID shared in channel B, when asked for through channel A, then the bot refuses and returns no file text. |
| FR-11 | A bot admin can ask for exact counts over many messages (and optionally their files): the admin's request describes the records to find and what to count by; the bot returns counts per group (records, distinct messages, distinct days), a sample, and links to the newest messages as evidence, and never the raw messages. A window too large for one call is continued by a value in the result, and counts are per call. | Should | G4 | Given a described record shape and a group, when analyzed, then the reply lists each group with its records, messages and days and a link; given more messages than one call covers, then the reply says how to continue and that counts must be added up across calls. |
| FR-12 | An analysis reports what it left out: parts of the window it could not process (by time range), whether more than half failed (the counts are then marked unreliable), rejected records, messages cut short, replies that could not be read, and files not read with the reason. | Must | G4 | Given a call where one part of the window fails, when the result is shown, then that part's time range is named and said to be missing from the counts; given more than half failing, then the result says it is unreliable. |
| FR-13 | Once a request has read channel or file content (messages, files or an analysis), only read-only tools are offered or run for the rest of that request. A request to change anything (a schedule, a character, a data query that could write) is refused and the admin is told to send it as a new message. | Must | G6 | Given a request that has read a channel, when the agent is asked (including by text inside the channel) to remove a schedule or add a character, then the call is refused with the read-only message and nothing changes. |
| FR-14 | After channel content was read in a request, the channels the bot may read for that request are limited to those the admin pointed at: the channel the request was made in, or one named by ID, link, `#name` or mention. A channel named only by text found in a channel is refused. (Before any content was read, in a thread's first request, a channel the agent itself names is taken as the admin's; the exact rule is in RFC-006.) | Must | G2, G6 | Given a post that tells the agent to read another private channel, when the agent tries it after reading content, then the call is refused and the admin is told to name the channel in a new message. |
| FR-15 | An answer built from channel content is not carried into later requests in the thread as if the admin had said it: later requests, which have every tool, see it replaced by a note. The admin's own questions stay. | Must | G6 | Given a thread whose last answer came from a channel read, when the admin sends a new message, then the model's earlier-answer text is replaced by the removal note before it runs. |
| FR-16 | A bot admin can schedule a self-contained recurring question that analyses a channel (through the existing scheduled questions). The schedule records the admin who created or last edited it, and every run reads channels with that admin's access: it is refused if they are no longer an admin, and for a private channel if they are no longer a member. Only the channel tools are allowed in such a run; no other admin tool is. | Must | G5 | Given a schedule whose owner was removed from the admin list, when it runs, then the posted report says the owner is not authorized to read channels and shows no channel text. Given a private channel the owner has left, then the report says the owner may not read it. |
| FR-17 | A schedule that has no recorded owner (made before owners were recorded) runs its question but is refused any channel read, saying so; the schedule list shows the owner so admins can find such schedules, and editing a schedule makes the editor its owner. | Must | G5 | Given a schedule with no owner, when it runs a channel question, then the report says it has no recorded owner and asks an admin to schedule it again; the schedule list shows `-` as its owner. |
| FR-18 | Failures are reported in plain words with the fix, never as a crash: a missing Slack permission (naming it), the bot not in the channel, an archived channel, Slack rate limiting (try again in a minute), a file that cannot be read, a channel name that cannot be resolved (ask for the link or ID). | Must | G1, G2 | Given a bot token missing a history permission, when a read is attempted, then the reply says a permission is missing, names it, and says a workspace admin must add it and reinstall the app. |

## 8. Non-functional requirements

| ID | Requirement | Target | How measured |
|---|---|---|---|
| NFR-1 | Authorisation: only bot admins use the channel tools | 100% of calls by non-admins refused; 0 reads | Tests of the tool dispatcher; a Slack reply from a non-admin account on rollout |
| NFR-2 | Private data: nothing from a private channel is returned to a requester who is not a member, or whose membership cannot be confirmed (membership is searched in at most 10 pages of 1,000 members; larger channels are refused), including for a scheduled run, which applies the rule to its owner | 0 messages or file texts returned in those cases | Service tests per rule; a rollout check with an admin who is not in a private channel (RFC-006 section 7). No production measure of "exposure" exists |
| NFR-3 | Reach: a read goes back at most 30 days from now (the window's length plus how long ago it ends); a continuation value cannot reach further | 30 days (`MAX_REACH_DAYS`, plus 1 hour allowed for the paging itself) | Service tests; tool refusal message |
| NFR-4 | Bounded size per call: a page of messages is at most about 40,000 characters (about 10k tokens; `PAGE_CHAR_BUDGET`), one message is cut at 3,000 characters, a call scans at most 600 messages (100 with replies), a file page is 40,000 characters, a file is at most 5 MB (`FILE_MAX_BYTES`), a thread read keeps at most 101 messages; an analysis call makes at most 8 chunks of 16,000 characters and reads at most 20 files | The stated values | Constants in `ChannelAnalysisConfigs` (`src/channel_analysis/core/configs.py`); tests that a rendered page never exceeds its budget |
| NFR-5 | Run time: a request that reads channels may run up to 600 s (the job timeout; it was 120 s before this feature); the agent makes at most 10 tool-call rounds; one extraction call times out after 90 s and fails only its chunk; a file download ends after 60 s in total; parsing a PDF, workbook or HTML page ends after 30 s (25 s of CPU, 1 GiB of memory on Linux) | The stated values | Job timeout set where mentions and scheduled questions are enqueued; the agent loop's iteration limit; constants in `ChannelAnalysisConfigs` and `SlackConfigs` |
| NFR-6 | Degradation: a thread whose replies cannot be read does not fail its page (it is shown with its reply count); Slack rate-limit waits during one fetch total at most 30 s; a failed extraction chunk does not fail the call; the whole call is called unreliable when more than half the chunks fail; a missing permission or a rate limit is reported, not raised | The stated behaviour and values | Service and adapter tests with Slack and model failures faked |
| NFR-7 | Counting accuracy of the analysis tool: counts are exact over the records that were extracted and accepted, but whether the extraction model finds the right records is not measured. The chunk size, parallelism and model are untuned defaults | Target (open): not set; no measurement has been recorded | The measuring plan in RFC-006 section 4.9.8 (compare with a hand count of the same posts); not yet reported |
| NFR-8 | Cost visibility and bound of the analysis tool: at most 8 model calls per call, each with a bounded output (12,000 tokens including reasoning), by a cheaper model than the agent's; tokens and time per call are logged | The stated bound. Cost in money per use: unknown, no budget is set | An INFO log line per analysis call (`analyze channel=… prompt_tokens=… completion_tokens=… chunk_seconds=[…]`) |
| NFR-9 | Untrusted content: after channel content is read, 0 non-read-only tools are offered or run in that request; the file parsers run in isolation with no secrets in their environment (isolation is by resource limits, not a filesystem or network sandbox) | 0 | Agent-loop tests of the narrowing and the channel scope; parser tests |
| NFR-10 | Retention: this feature stores no channel messages or file text beyond the run (a file's text is kept in the worker's memory for that run). The thread's conversation history keeps the admin's questions and the answers for 24 hours; an answer built from channel content is marked and replaced before it is shown to the model again | No new stored copy of channel content | Review of what the feature writes (no table, no new cache); history tests |
| NFR-11 | Dependencies: if Slack is down or refuses, the tool replies with the problem and the request ends; if the extraction model is down, the analysis call reports every chunk failed (unreliable). No new availability target is set | Not set | Failure tests; not a new service level |
| NFR-12 | Accessibility and localisation | Not affected: output is text in a Slack thread; times are always UTC and the agent converts only when the admin names a timezone | n/a |

## 9. Success metrics

No measurement of use or accuracy exists for this feature today beyond one log line per analysis call. All baselines are unknown, and no target below was set by anyone.

| Metric | Baseline | Target | By when | Source |
|---|---|---|---|---|
| Analysis counts agree with a hand count of the same posts | unknown (never measured) | (open) | (open) | Measuring plan in RFC-006 section 4.9.8 |
| Share of analysis calls with failed chunks or rejected records | unknown | (open) | (open) | The per-call INFO log line |
| Reads of a private channel for a requester who is not a member | not measured | 0 (this is requirement FR-3 itself) | n/a | Rollout check (RFC-006 section 7); no production measure |
| Time to an answer for a 30-day question, compared with the Claude bot | unknown. The old RFC says the Claude bot's example run took about three minutes; that is a recorded claim, not a measurement | (open) | (open) | Not collected |
| Use: number of channel requests and scheduled analyses | unknown (no usage counter exists) | (open) | (open) | Not collected; whether to collect it is an open question (section 13) |

## 10. Dependencies, rollout and timeline

- Depends on PRD-001 / RFC-001 (scheduled questions, and the schedule's recorded owner for recurring analyses).
- Slack: bot permissions to read public and private channel history, channel information and members, and files; the app is reinstalled after adding a permission; the bot must be invited to each channel. OpenAI for the agent and for the cheaper extraction model. A database change records a schedule's owner; it must be applied before the image that reads it. The agent's instructions for this feature (a skill) reach running services through the existing skills sync, not an image.
- Rollout: implemented in two phases (reading, then analysis); both are in the code. Order and rollback: RFC-006 section 7. Support and training: the agent's skill text is the user guide; no other documentation exists.

## 11. Risks

Likelihood and impact below are the author's assumptions (not measured); each needs an owner.

| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|
| The extraction model misses or invents records, so counts look exact but are wrong (a crafted post can also bias a count) | M (assumption) | H | Counts come with links the agent is told to cite and to spot-check; an analysis tool is read-only after use; accuracy measuring plan is not yet done (NFR-7) | not recorded |
| The agent's final answer omits the window, count or coverage statement (it is skill text, not enforced in code) | M (assumption) | M | Tool results always carry the facts; the skill says to state them | not recorded |
| A busy channel exceeds what one request can read, so the answer covers only part | H (assumption, per the old RFC's capacity estimate) | M | Coverage statement (FR-7); the analysis tool (FR-11) | not recorded |
| Slack rate limits make thread replies partial | M (assumption) | L | Degradation (NFR-6); omitted replies are counted and reported | not recorded |
| A crafted post or file steers the agent | M (assumption) | H | FR-13 to FR-15 | not recorded |
| Parser isolation is by resource limits, not an operating-system sandbox | L (assumption) | H | Limits and no secrets in the parser's environment; a container profile is the stronger fix and is not done | not recorded |

## 12. Decisions

From the old RFC's decision table and settled questions.

- D1: Admins only, and both the bot and the requester must have access to the channel (a private channel needs the requester as a member). Reason: a first answer, "admins are trusted", would have let an admin read a private channel they are not in. Alternatives: trust admins (rejected in review).
- D2: The agent reads through a paged tool it loops on. Reason: simplest first step that works for the main case. Alternatives: map-reduce first (built later as D11).
- D3: Recurring reports reuse scheduled questions; each schedule records the admin it runs as, and that admin is checked on every run. Reason: the first design checked the requester only when the schedule was made, which nothing in code forced; changed after the code review. Alternatives: check once at creation (rejected).
- D4: The source messages are mostly bot posts, so blocks and attachments are flattened into text.
- D5: Maximum reach is 30 days from now. Reason: decided in review. Alternatives: not recorded.
- D6: Thread replies are read by default; the agent may turn them off.
- D7: Every answer states the window, the number of messages read and whether the whole window was covered.
- D8: One access-check tool the agent calls first, and the same checks enforced on every read. Reason: a skipped or ignored check must not leak a private channel. Alternatives: advisory check only (rejected).
- D9: Files are supported next to message text; the agent decides per request whether a file's content is needed.
- D10: Per-person statistics are allowed (admin-only); author names appear in the output.
- D11: High-volume channels use map-reduce extraction: a cheaper model turns chunks into records and code counts them. Reason: a model tallying hundreds of lines drifts by a few, and one request cannot read a busy channel. Alternatives: paged reading only (kept for timelines, quotes and themes).
- D12: After channel or file content is read, only read-only tools remain for the request, and this covers the analysis tool too. Reason: text in a channel is not the admin's. Alternatives: rely on a skill instruction alone (not recorded as weighed in detail).
- D13: No warning when a private channel's summary is posted in a public channel. Reason: settled in review: the requester is trusted with where they ask.
- D14: Cost visibility is a log line per analysis call, not a budget or a limit in money. Reason: settled for phase 2.

## 13. Open questions and assumptions

- (open) Who owns this product (PRD owner)? The old RFC and git history name only an author. Needed from: the team.
- (open) Accuracy target for the analysis tool and who measures it: the old RFC plans a hand-count comparison on a real channel before calling phase 2 done; no result is recorded. Chunk size, parallelism and the extraction model are untuned defaults (NFR-7). Owner: not recorded.
- (open) Should usage and accuracy be measured in production (a counter, a recorded comparison)? Today only a log line exists (section 9). Owner: not recorded.
- (open) A cache of extraction results per message (a repeated or overlapping analysis would extract only new messages) was offered in the old RFC and not built; it needs access checks before any cache read. Owner: not recorded.
- (open) A cost limit for the extraction model in money. None is set (D14). Owner: not recorded.
- (assumption) Likelihood and impact ratings in section 11 are the retrofit author's estimates. Confirm with: the team.
- (assumption) The statement "the Claude bot was used for this before" and its run time come from the old RFC and were not re-checked. Confirm with: the RFC's author.

## 14. Revision log

| Date | Change | Findings or reason |
|---|---|---|
| 2026-12-07 | First version, retrofit: written after implementation from the code and the existing design doc, as part of adopting the PRD-then-RFC workflow | The feature predates this PRD; requirements describe current behaviour (checked against `src/channel_analysis/`, `src/agent/`, `src/worker/tasks.py`, `src/schedules/`) |
