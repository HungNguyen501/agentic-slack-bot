# PRD-002: Data access request form

| | |
|---|---|
| Status | Approved |
| Owner | not recorded (open): the product owner must be named by the team; this PRD was written after the feature shipped |
| Reviewers | n/a, written after the feature was implemented; reviewers are not recorded |
| Last updated | 2026-12-07 |
| Related | RFC-002 [RFC-002-data-access-request-form.md](../rfc/RFC-002-data-access-request-form.md) (design and rollout). Uses the recurring-job capability of RFC-001 [RFC-001-scheduled-reports.md](../rfc/RFC-001-scheduled-reports.md) for scheduled dataset sync |

This PRD was written afterwards from the code and the existing design document. Where a statement comes from the code, the source is named. Statements the team has not measured or confirmed are marked (open) or (assumption) in section 13.

## 1. Overview

Row-level access to Databricks data (a person or service identity that may see only some locations or markets of a company) used to be requested outside Slack and applied by hand (the old design document says "manual, ticket-driven"; how long that took is not measured, see section 9). The people who ask for access and the people who approve it already work in Slack. This feature lets a user ask the bot for access in a Slack thread, fill in one form, and lets a designated reviewer approve or reject it by replying in the same thread. An approval produces a pull request against the data platform's governance configuration, which a human then merges. The form's location, company and tag choices are reference data that changes with the business, so the feature also keeps a copy of that data up to date from Databricks, on demand or on a schedule, so a change to a location needs no software release.

## 2. Product type and size

- Type: service or API (a Slack bot feature, no screen of its own beyond a Slack message and a Slack form).
- Size: medium. It has two user-facing flows (request and review) and one admin capability (reference data sync) that the first depends on.
- Skipped sections: none of the numbered sections is skipped. Section 10 (rollout and timeline) is one paragraph because the feature is already in production, and section 9 has no baselines because none were ever measured.

## 3. Goals and non-goals

### Goals

- G1: A user can ask for row-filter access to Databricks data from a Slack thread, without filing a ticket by hand.
- G2: Only designated reviewers can approve or reject a request, and only for request types enabled in the channel it was made in. Every request and its outcome stays on record.
- G3: An approval produces the governance change (the identity, its group membership, the access rule) without anyone editing configuration by hand, and it stays a reviewable pull request: the bot never applies the change to production itself.
- G4: The form's choices (locations, companies, tags) follow Databricks without a software release, and the form never shows a half-updated or unusable list.
- G5: The flow is safe against mistakes: invalid input is stopped on the form, late clicks and late approvals are refused, and a retry never duplicates a change.

### Non-goals

- Request types other than row-filter access, and requests that originate as a plain user identity: the form offers only service principals today (see section 12, D8).
- Automatic merging of the pull request, or any change to production by the bot. The reviewer merges on GitHub.
- Sweeping expired requests or notifying anyone when a request expires. Expiry is enforced only when someone tries to act on the request.
- Removing or changing existing access (revocation). Only adding or updating is supported.
- Syncing arbitrary reference data for other features' users: the sync capability is generic, but only the form's two datasets are in scope for this PRD.
- Turning the form's fixed lists (filter column, scope column, principal type, groups) into synced data. Revisit if the groups start changing.

## 4. Scope

| In this release (already shipped) | Out of this release |
|---|---|
| Request button, form, validation, one request per person | Request types other than row-filter access |
| Reviewer approve / reject by reply, with expiry | Revocation of access |
| Approval opens one pull request per ticket | Auto-merge, and any deploy step in this bot |
| Service principal found or created, added to requested groups | Plain-user requests from the form |
| Admin sync of the form's reference data: now, scheduled, listing | Automatic expiry sweep or reminders to reviewers |
| Refusal to offer a form when the reference data is missing or cannot fit Slack's limits | A review separate from the requester (see open questions) |

## 5. Users

- **Requester (any user)**: anyone in a Slack channel where the bot is present and the request type is enabled. Wants access for themselves or for other people (by email). Blocked today by the manual process, and has no way to see where a request stands other than the Slack thread.
- **Reviewer**: a Slack user listed as an approver for that request type. Wants to approve or reject quickly, and to know exactly what will change before merging. Reviewers are configured per request type, separately from bot admins.
- **Bot admin**: a Slack user listed as an admin of the bot. Keeps the form's reference data fresh and can schedule that. Not required to be a reviewer or a requester.
- **Data platform owner** (not a Slack role): owns the governance repository where the pull request lands, and merges it. Needs a complete, readable pull request.

## 6. User journeys

1. Request and approve: a requester asks the bot for access in an enabled channel → the bot posts a button → the requester clicks it, fills the form and submits → the bot posts one summary in the thread with a request per person, naming the reviewers → a reviewer replies `approve <id>` → the bot replies with a pull request link and says merging is the remaining step → the data platform owner merges. Failure: the channel is not enabled, so the bot declines and posts nothing else; or the button is older than an hour and the bot says so in the thread.
2. Form errors: the requester enters an email with a comma or a malformed address → the form shows an error on the field and stays open. Failure: Slack or the bot's cache is unreachable at the click, so no form opens; the requester clicks again later.
3. Reject: a reviewer replies `reject <id>` → the request is closed and nothing changes in Databricks or GitHub. Failure: someone who is not a listed reviewer replies, and is told so; nothing changes.
4. Admin keeps the data fresh: an admin asks the bot which datasets exist, syncs one now, and schedules a daily sync → a failed run is posted in the chosen channel. Failure: the source query fails or returns nothing, the previous data stays in use, and the admin is told why.
5. First use after deployment: an admin syncs both datasets once → only then can a requester get a form. Failure: before that, a requester is told an admin must sync the data first.

## 7. Functional requirements

| ID | Requirement | Priority | Goal | Acceptance criteria |
|---|---|---|---|---|
| FR-1 | Any user shall be able to ask the bot for data access in a Slack thread and get a button that opens the request form, but only in a channel where that request type is enabled. Otherwise the bot declines politely and records nothing. | Must | G1, G2 | Given a channel where the request type is enabled, when any user asks, then the thread gets a message with an "Open Form" button that says the button lasts 60 minutes, and no request is recorded yet. Given a channel where it is not enabled (or the type is unknown), when a user asks, then the bot declines, posts no button and records nothing. |
| FR-2 | The bot shall not offer the form when the reference data it needs (locations, companies, tags) has never been synced, and shall tell the user an admin must sync it. | Must | G4, G5 | Given the locations or tags data was never synced, when a user asks for access in an enabled channel, then the bot says the form cannot open and that an admin must sync the data, and posts no button. |
| FR-3 | The bot shall not offer the form when the synced data cannot make a form Slack accepts (empty, missing a needed column, or over Slack's size limits), and shall name what to fix in the source data. | Must | G4, G5 | Given synced data with a choice longer than 150 characters, or more than 100 company keys or tags, or more than 100 option groups, when a user asks, then the bot declines and names the problem, and posts no button. |
| FR-4 | The requester shall be able to open the form from the button, attributed to the person who clicked (not necessarily the person the button was posted for). The form shall offer the locations, companies and tags as they were when the button was posted. | Must | G1, G4 | Given a valid button, when a user clicks it, then the form opens within Slack's trigger window and the request is recorded against the clicker. Given the data changed after the button was posted, then the form still shows the data of the posting time. |
| FR-5 | A button shall stop working 60 minutes after it was posted. A click after that, or on a button whose option data is no longer available, shall post a notice in the thread that the button expired and ask the user to ask again. | Must | G5 | Given a button older than 60 minutes, when it is clicked, then no form opens and the thread gets a message that the button has expired. |
| FR-6 | The form shall collect a ticket id, one or more user emails (one per line), a filter column, an allowed value, a scope column, a scope value, a principal type, groups and tags. On submit the bot shall check the emails (no commas, valid format, at least one) and show errors on the form before it closes, so nothing is queued for a bad entry. | Must | G5 | Given an email line with a comma, or a malformed or empty list, when the requester submits, then the form stays open with an error on the email field and nothing is recorded. |
| FR-7 | A valid submission shall produce one independent pending request for each distinct email (the same email twice, in any letter case, counts once), each identifying the requested access, and the bot shall post one summary in the thread with each request's id, its expiry time, the reviewers mentioned, and how to approve or reject it. | Must | G1, G2 | Given a submission with N distinct emails, when it is accepted, then N pending requests exist, each expiring 24 hours after creation, and the thread shows N request ids with approve and reject instructions and mentions of the reviewers. |
| FR-8 | The bot shall check again, when a submission is processed, that the request type is still enabled in the channel, and refuse if it is not. | Must | G2 | Given the request type was disabled for the channel after the button was posted, when the form is submitted, then the thread gets a message that requests are no longer available there, and no request is recorded. |
| FR-9 | A reviewer shall be able to approve or reject a request by replying `approve <id>` or `reject <id>` in the thread the request was submitted in. Approval and rejection are exact keywords, not the bot's interpretation. A reply that names no id gets a prompt for one, and a reply that names several ids gets a request to act on one at a time. | Must | G2 | Given a pending request, when a listed reviewer replies `approve <id>` or `reject <id>` in its thread, then the request is decided. Given no id or two ids, then the bot asks for exactly one and changes nothing. |
| FR-10 | The bot shall refuse a decision from anyone who is not in that request's reviewer list, on a request that is already decided, on a request past its 24-hour expiry, or on an id that belongs to another thread, and shall say which. | Must | G2, G5 | Given a non-reviewer replies approve, then the bot says they are not a listed reviewer and nothing changes. Given an already decided or expired request, then the bot says so and nothing changes. Given an id from another thread, then the bot says no pending request was found in this thread. |
| FR-11 | On approval the bot shall check again that the request type is still enabled in the request's channel, and refuse if it is not. | Must | G2 | Given the request type was disabled for the channel after submission, when a reviewer approves, then the bot refuses and the request stays pending. |
| FR-12 | On approval of a service principal request the bot shall make sure the service principal for the email exists in Databricks (creating it if needed) and is a member of the requested groups. | Must | G3 | Given a request for an email with no service principal, when it is approved, then the service principal exists afterwards and is in the requested groups. Given one already exists, then no second one is created. |
| FR-13 | On approval the bot shall open a pull request on the data platform governance repository that adds the access rule for the request (and refreshes the list of service principals for a service principal request), put the pull request link on the request and in the reply, and tell the reviewer that merging is the remaining step. The bot shall never merge it. | Must | G3 | Given an approved request, then a pull request is open with the rule, the reply links it and says merging applies the change, and the pull request is not merged by the bot. |
| FR-14 | Requests that share a ticket id shall share one pull request, which is updated to describe all of them. Approving the same request again, or retrying after a partial failure, shall not add a second copy of the rule or a second pull request. | Must | G3, G5 | Given two requests approved under one ticket, then one pull request is open and its description lists both. Given an approval repeated after an interruption, then the rule appears once and there is still one pull request. |
| FR-15 | A rejection shall close the request and change nothing in Databricks or on GitHub. | Must | G2 | Given a pending request, when a reviewer rejects it, then its status is rejected, no service principal is created and no pull request is opened. |
| FR-16 | Every request shall be kept as a record with who asked, in which thread, the reviewers, the access asked for, its status, the pull request link once approved, and its expiry. | Must | G2 | Given any submitted request, then a record with those facts can be read afterwards, and its status changes only through approve or reject. |
| FR-17 | A bot admin shall be able to ask the bot to list the reference datasets (what each is for, when it last synced, whether the last attempt worked, how many rows, whether it has a recurring sync), and to sync one now. A user who is not a bot admin shall be refused. | Must | G4 | Given a bot admin, when asked to list or sync a dataset, then the bot answers with the status or the new row count. Given any other user, then the bot refuses and nothing is synced. |
| FR-18 | A sync shall replace a dataset only with a complete, non-empty result. If the source query fails, times out or returns nothing, the previous data stays in use and the reason is recorded where an admin can read it. | Must | G4, G5 | Given a failing or empty source query, when a sync runs, then the form keeps offering the previous data and the dataset's status shows the failure reason. |
| FR-19 | A sync that would shrink a dataset of 10 or more rows below half of its size shall be refused unless a bot admin explicitly forces it. An empty result can never be forced. | Must | G4, G5 | Given a stored dataset of 100 rows and a result of 40, when a sync runs without force, then it is refused and the old data stays. Given an empty result, then it is refused even with force. |
| FR-20 | Only one sync of a dataset shall run at a time. A second request while one runs shall be refused, not queued, and a scheduled run that finds one running shall do nothing. | Should | G5 | Given a sync of a dataset is running, when another is requested, then it is refused with a message to try again shortly. |
| FR-21 | A bot admin shall be able to schedule a recurring sync of a dataset with a cadence and a channel for failure reports. There shall be at most one recurring sync per dataset, the cadence shall not be more frequent than every 60 minutes, a successful run shall post nothing, and a failed run shall be posted in the chosen channel. | Should | G4 | Given a cadence under 60 minutes, then the bot refuses and states the minimum. Given a dataset that already has a recurring sync, then the bot returns the existing one instead of creating another. Given a failed scheduled run, then the channel gets a message naming the dataset and the reason. |

## 8. Non-functional requirements

| ID | Requirement | Target | How measured |
|---|---|---|---|
| NFR-1 | Slack's trigger window: the form must be opened (or the click acknowledged) inside the window Slack gives after a button click, which the code treats as about 3 seconds. Looking up the form's choices must give up after at most 1 second. If it cannot finish, no form opens, no half-recorded request exists, and the user can click again. | Option lookup deadline 1.0 s (receiver code); Slack window about 3 s (code comment, Slack's documented behaviour); 0 requests recorded by a failed click. Whether the real click-to-form time stays inside 3 s under load is not measured: (open) | Receiver log of a timed-out lookup; a test that makes the cache slow; click-to-open time measured in staging (no instrument exists today) |
| NFR-2 | Authorisation: anyone in an enabled channel may start a request (no admin or whitelist needed); only a reviewer listed on that request may decide it; only a bot admin may list, sync or schedule datasets; an unlisted user is refused every time. | 0 decisions or syncs accepted from a user who is not allowed. | Tests per role; Slack replies |
| NFR-3 | Expiry: a form button lasts 60 minutes from posting; a pending request lasts 24 hours from creation. After that the action is refused, whatever the user does, with no dependence on a background job. | 60 min and 24 h, exact; 0 approvals after expiry | Value in the button and the request record (code: `ACCESS_REQUEST_BUTTON_TTL_SECONDS = 3600`, database default of 24 hours) |
| NFR-4 | Data exposure: the requested emails, access scope and ticket id appear only in the Slack thread, the request record and the pull request; no credential appears in Slack, the pull request or the logs; the bot's logs do not record the submitted values, only counts. The form's reference data holds company, location, market, store id and tag names only, no personal data. | 0 credentials or submitted emails in logs; the reference data queries select only those columns (the two registered queries, V11 migration) | Log review; test that checks the logging call (code logs request type, requester id and recipient count only) |
| NFR-5 | Job time limits: a submission is processed within 120 seconds; a scheduled sync within 300 seconds; a reference-data query is cancelled after 50 seconds and is refused above 50,000 rows. | 120 s, 300 s, 50 s, 50,000 rows | Job time-out settings in the receiver and scheduler; the query client's own limits |
| NFR-6 | Retry safety: repeating or retrying an approval produces no second pull request and no second copy of the rule; a request decided once cannot be decided again. Known gap: two reviewers answering at the same moment is not guarded (see section 13). | 0 duplicate pull requests, 0 duplicate rules in the tested retry cases | Replay of an approval in a test |
| NFR-7 | Behaviour when a dependency is down. Slack: no form or reply, nothing recorded for that step. Redis (the job queue and cache): a form click is acknowledged without a form and nothing is queued, and the user can click again; new requests cannot be taken at all. Supabase (the bot's database): the bot says it could not check eligibility and posts no button; a submission that cannot be recorded is lost to the user (no message). Databricks: a sync fails and keeps the old data; an approval fails and the request stays pending. GitHub: an approval fails and the request stays pending. In every case the request is not marked approved unless the pull request exists. | Request stays pending in 100% of the approval failures tested | Fault-injection tests per dependency; Slack replies |
| NFR-8 | Freshness of the form's choices: a form shows data no older than its button (at most 60 minutes older than the click) plus the time since the last successful sync. | At most 60 min plus the sync interval chosen by the admin; the interval itself is not fixed: (open) | Snapshot time vs click time; `last synced` shown by the list command |
| NFR-9 | Availability and capacity of the whole flow, and request volume per day. | Not set: (open), owner to confirm. No volume figure exists in the code or the old document | n/a |
| NFR-10 | Cost per use. Asking for access goes through the bot's language model like any question. Submission, approval, rejection and sync call no language model. | 0 model calls after the request is made; cost of the one model call per request: unknown | Count of model calls per flow; billing, not instrumented per feature |
| NFR-11 | Retention of requests and synced data: kept until removed by a person. The code never deletes a request or a snapshot. | Not set: (open) | Database inspection |
| NFR-12 | Accessibility and localisation: not affected. The form is a Slack form in English with Slack's own accessibility; no other language or surface is in scope. | n/a | n/a |

## 9. Success metrics

| Metric | Baseline | Target | By when | Source |
|---|---|---|---|---|
| Time from a request being submitted to it being approved | unknown: never measured. The old document's claim "days to minutes" is an (assumption), not a recorded measurement | (open) | (open) | Request records hold a created time and an updated time; no query or dashboard exists |
| Time from approval to the pull request being merged | unknown | (open) | (open) | GitHub; not recorded by the bot |
| Share of requests that end rejected or expired | unknown | (open), no target implied | (open) | Request records |
| Failed form opens (expired button, option lookup failure) per week | unknown | (open) | (open) | Receiver logs; no counter exists |
| Reference data staleness: age of the last successful sync of each dataset | unknown | (open) | (open) | The list command shows the last sync time |

## 10. Dependencies, rollout and timeline

Depends on: Slack (messages, form, interactivity), Databricks (identity directory, SQL warehouse), GitHub (the data platform repository), the bot's database and job queue, and, for scheduled syncs, the recurring-job capability of RFC-001. The feature is already live for one bot and one request type; further request types are added as configuration without a release, unless the form needs new fields. The one rollout constraint worth knowing for any future change: the button, the form's data snapshot and the code that reads them are shared between the receiver and the worker, so they change together (see RFC-002 section 7). No timeline: the work is done, and no dates are recorded in the existing document beyond its creation date.

## 11. Risks

| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|
| A reviewer approves their own request (nothing forbids a requester who is also a reviewer) | (open) | H: grants access without a second person | (open) a separation-of-duties rule, or accept it because the pull request is still reviewed on GitHub | not recorded |
| Reviewer list in force is the one at the time the button was posted, so a removed reviewer can still decide requests already in flight | (open) | M | (open) re-read the reviewers at decision time | not recorded |
| The bot's database or job queue fails after the form closes, and the user gets no message | (open) | M: request silently lost | (open) post a failure notice or retry | not recorded |
| The tags data is incomplete because the bot's Databricks identity cannot see every row filter | M, known | M: a tag cannot be requested | The shrink refusal catches a sudden drop only; a one-off check by the admin | not recorded |
| An expired request stays pending forever in the records | H, by design | L | Expiry is checked on action; no sweep (non-goal) | not recorded |
| Two reviewers decide the same request at the same moment | L | M | (open) | not recorded |

Likelihood and impact marked L, M, H come from reading the code; none was measured. "(open)" in the likelihood column means the team has not assessed it.

## 12. Decisions

- D1: The form opens straight from the click, and its fields are checked before the form closes. Reason (from the old document): Slack requires the form to open within seconds and requires field errors on the submission response itself; a queue cannot guarantee either. Alternatives: handle both through the job queue: not chosen for the same two reasons.
- D2: Approve and reject are exact keywords handled as plain rules, not as something the bot infers. Reason (code comment in the review module): predictable, testable behaviour for a security decision. Alternatives: let the language model decide intent: not chosen.
- D3: Reviewers are listed per request type and channel, separately from the bot's general admin list. Reason: different data domains can have different reviewers by configuration. Alternatives: reuse the admin list: not chosen; the old document asks to confirm this stays intentional (section 13).
- D4: One request per person in a submission. Reason: each person can be approved or rejected on its own. Alternatives: one request per submission: not recorded as considered.
- D5: Eligibility is re-checked when a submission is processed and when an approval is made, not only when the button is posted. Reason: the configuration can change between steps. Alternatives: trust the button: not chosen.
- D6: Approval opens a pull request and never merges it; one pull request per ticket. Reason (code and old document): keeps a human sign-off and an audit trail on the governance repository. Alternatives: apply directly or auto-merge: not recorded as considered.
- D7: The form's location, company and tag choices come from reference data copied from Databricks into the bot's own store, replaced as a whole, with refusal of empty or sharply smaller results. Reason (old document): they used to be fixed lists in the code, so every change needed a release; and the bot must not query Databricks while someone opens a form. Alternatives: keep them in code (the previous state); query Databricks live at click time: not chosen.
- D8: Only service principal requests are offered by the form today; the plain-user path exists in the review step but is not reachable from the form. Reason: not recorded; (open) confirm.
- D9: Unexpired-but-pending requests are not swept. Reason (old document, "Discussions"): expiry is enforced when someone acts. Alternatives: a background sweep: not built.

## 13. Open questions and assumptions

- (open) Who owns this product (PRD owner), and who are its reviewers? Owner: the team lead of the data platform team to name; needed before the next change to the feature.
- (assumption) Manual, ticket-driven access requests took "days" and the feature cut this to "minutes" (old document, Business Impact). No measurement is cited. Confirm with: the data platform team; take a baseline from tickets and from request records.
- (open) May a requester who is also a listed reviewer approve their own request? The code allows it. Owner: data platform owner.
- (open) Should the reviewer list be read again at decision time? Today a reviewer removed after the button was posted can still decide that request. The old document says a revoked reviewer takes effect immediately; the code does not do that (see RFC-002 implementation notes). Owner: data platform owner.
- (open) Should the requester get a message when a submission cannot be recorded (database or queue down)? Today the form closes and nothing follows. Owner: bot maintainers.
- (open) Retention of requests and synced data, and who may read the records (no delete exists). Owner: data platform owner, with whoever owns privacy for the workspace.
- (open) Availability, volume and click-to-form time targets (NFR-1, NFR-8, NFR-9). Owner: bot maintainers.
- (open) Why only service principals are offered (D8) and whether plain-user requests are wanted. Owner: data platform owner.
- (open) Whether two simultaneous decisions on one request should be prevented. Owner: bot maintainers.
- (assumption) Reviewers act in the thread within the 24-hour limit; no data says how often requests expire unused. Confirm with: data platform team, from request records.

## 14. Revision log

| Date | Change | Findings or reason |
|---|---|---|
| 2026-12-07 | First version, written from the code and the existing design document (now RFC-002) | Retrofit to the PRD-first workflow; the old document had no PRD ("PRD Link: none") |
