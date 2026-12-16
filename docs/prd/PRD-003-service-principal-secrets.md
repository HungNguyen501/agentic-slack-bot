# PRD-003: Service principal secret generation

| | |
|---|---|
| Status | Approved (FR-1 to FR-10 on 2026-12-07; the changes of 2026-12-16 were requested and approved by hungnguyen: FR-1 to FR-6 and FR-8 to FR-10 withdrawn, FR-11 to FR-13 added; no other reviewer recorded) |
| Owner | (open) no product owner is recorded. The RFC's author is hung@100xteam.ai |
| Reviewers | n/a, written afterwards for a feature that was already built; reviewers are not recorded |
| Last updated | 2026-12-16 |
| Related | [RFC-003](../rfc/RFC-003-service-principal-secrets.md) (design, implemented; superseded by [RFC-011](../rfc/RFC-011-service-principal-credentials-scope.md), accepted, for the 2026-12-16 change). Related feature: the data access request flow ([RFC-002](../rfc/RFC-002-data-access-request-form.md)) creates the service principals this feature issues secrets for; PRD-002 FR-34 and FR-35 carry the 2026-12-16 change into that flow |

## 1. Overview

A reviewer who needs the OAuth client secret of a Databricks service principal (the `svc-<email>` accounts that approved data access requests create) has to get it outside Slack, in the Databricks console or through a ticket. The bot lets a reviewer ask for it in the Slack thread where they already work. Because a secret is a live credential, the bot must not put it in the channel, where it would stay readable by anyone with access to the channel or to Slack's export and audit tools. The need is as stated in the original design document; how often reviewers ask, and how long the manual route takes today, are not measured anywhere in the repo (see section 9).

Changed on 2026-12-16 (requested by hungnguyen): reviewers and admins can no longer ask the agent to show credentials, and that feature is shut down (FR-1 to FR-6 and FR-8 to FR-10 are withdrawn). Instead, when the bot approves a service-principal request it creates the principal's secret and stores it in the Databricks secret scope `service-principal-credentials` (key: display name, value: the credentials as JSON), overwriting the previous value (FR-11). The bot's database no longer stores credentials; it keeps only what is needed to check that a service principal exists, as a cache in front of Databricks (FR-13). Sections 4 to 6 and the requirements marked withdrawn describe the earlier behaviour.

## 2. Product type and size

- Type: service or API (Slack bot capability: one agent tool and one web link served by the bot).
- Size: small. One request type, one tool, one link. The non-functional section is longer than the size suggests because the feature hands out credentials.
- Skipped sections: none. Section 10 (dependencies, rollout and timeline) is one short paragraph because the work is done.

## 3. Goals and non-goals

### Goals

- G1 (withdrawn 2026-12-16): A reviewer gets a Databricks service-principal OAuth secret for a given service account from Slack, without using the Databricks console.
- G2 (withdrawn 2026-12-16): Only people configured as reviewers, in channels configured for it, can get a secret. A refused request changes nothing.
- G3: The secret's value is never posted in Slack, and is never part of the bot's conversation with the reviewer or the language model; the reviewer sees it once, on a page that works one time.
- G4 (withdrawn 2026-12-16): A still-valid secret is handed out again instead of a new one being created on every request, so the service principal's number of active secrets does not grow with every request.

### Non-goals

- Creating a service principal. The bot only issues secrets for service principals that already exist; creating one is the data access request flow.
- Secrets for service accounts that were not created through the bot (for example accounts of scheduled jobs and pipelines). Those are managed by the data team outside the bot.
- Revoking the secret a new one replaces. The old secret keeps working until it expires (open question Q6).
- Checking a stored secret against Databricks to find out that someone revoked it there (open question Q7).
- A second approver. The requester being a reviewer is the whole authorisation. There is no form and nothing waits for approval.
- Keeping a history of earlier secrets of a service account.
- Binding the view link to the requester. Today whoever opens the link first sees the secret (open question Q2).

## 4. Scope

| In this release (as built) | Out of this release |
|---|---|
| Ask for a secret in Slack by service account email; reviewer and channel check; reuse or create; one-time view link | Creating service principals; secrets for accounts not created through the bot |
| Capability closed until someone configures channels and reviewers for a bot | A user interface or agent tool to configure reviewers (it is configured directly in the database) |
| Plain-language refusals and error messages in the thread | Revocation of replaced secrets, reconciliation with Databricks, deletion of stored secrets, history, per-view audit (Q3, Q6, Q7) |

## 5. Users

- **Reviewer**: a person listed as a reviewer for this request type, for a bot, who asks in one of that bot's configured channels. Wants a service principal's secret to hand to the owner of a pipeline or a GPT user's tooling. Blocked today by the Databricks console / ticket detour.
- **Any other Slack user**: can talk to the bot but is not a reviewer, or asks in a channel that is not configured. Must be refused plainly, and must not learn anything about the service principal.
- **Whoever administers the bot's database** (role, not the Slack `admin_users` list; the bot has no tool for this): decides which channels and reviewers are configured for a bot. No change needs a deploy.
- **Scheduled questions**: a scheduled run has no requester and so has no reviewer status; see FR-3.

## 6. User journeys

1. Get a secret: reviewer mentions the bot in an eligible channel with the service account email, for example `braiden.haas@example.com` → the bot checks the email, the channel, the reviewer and that the service principal exists → it replies in the thread with a link and says it works once and for how many minutes → the reviewer opens the link and copies the secret. Failure: not a reviewer, wrong channel, malformed email or unknown service principal gives a plain refusal in the thread with next steps; Databricks, database or Redis trouble gives an error message and no link.
2. Ask again while a secret is still valid: the reviewer asks for the same account → same steps, no new secret is created, the link is a new one and shows the same secret. Failure: as above.
3. Reload or forward the link: the second open shows "This link has already been used or has expired." (HTTP 404). The reviewer asks the bot for a new link.
4. Ask before the capability is configured: the bot says secret generation is not available in this channel.

## 7. Functional requirements

| ID | Requirement | Priority | Goal | Acceptance criteria |
|---|---|---|---|---|
| FR-1 | (withdrawn 2026-12-16) A reviewer can ask the bot in Slack for the secret of a service principal, given its email, and gets back a link to view it. | Must | G1 | Given a reviewer in a configured channel and an existing service principal, when they ask for it by email, then the bot replies in the thread with a link and the reply contains no secret value. |
| FR-2 | (withdrawn 2026-12-16) Any user's request whose service account is not a well-formed email address is refused with a message saying so. | Must | G2 | Given any user, when they ask with `not-an-email`, then the bot replies that it does not look like a valid email address, and nothing is created, looked up or stored. |
| FR-3 | (withdrawn 2026-12-16) Only a reviewer, asking in a channel configured for this capability on that bot, is served. Any other user, channel, or a scheduled question (which has no requester) is refused with a plain message. | Must | G2 | Given a user who is not a reviewer, or a reviewer in a channel that is not configured, or a scheduled question, when a secret is requested, then the bot refuses, creates no secret, and posts no link. |
| FR-4 | (withdrawn 2026-12-16) Until channels and reviewers are configured for a bot, every request is refused as "not available in this channel". Configuring them needs no deployment. | Should | G2 | Given a bot with nothing configured, when a reviewer asks, then the bot says secret generation is not available in this channel. |
| FR-5 | (withdrawn 2026-12-16) The service principal must already exist, identified by the bare email address. If it does not, the request is refused, and the message says how to get one (a data access request for principal type "Service principals", or the data team for accounts not created through the bot). The bot never creates one. | Must | G1, G2 | Given a reviewer and an email with no service principal, when they ask, then the reply says none was found and gives those next steps, and no secret is created. |
| FR-6 | (withdrawn 2026-12-16) If a secret for that service account was handed out before and is still valid (active and not past its expiry), the same secret is handed out again. Otherwise a new one is created and replaces it. This holds across all bots of the workspace. | Must | G4 | Given a valid earlier secret, when a reviewer asks, then the viewed record has the earlier secret's id and no new secret exists in Databricks. Given an expired or non-active earlier secret, then the record has a new id, and the next request reuses it. |
| FR-7 | The secret's value is never posted in the channel or thread, never returned to the language model, and never saved in the conversation history. The only thing posted is the link. | Must | G3 | Given any successful request, when the thread, the conversation history and the model's input are read, then none contains the secret value. |
| FR-8 | (withdrawn 2026-12-16) The link works exactly once and expires after 10 minutes (600 s, `AgentConfigs.SECRET_LINK_TTL_SECONDS`) if unopened. A reload, a forwarded link, or two simultaneous opens never both see the secret. Every request, including a reuse of a valid secret, gets a new link. | Must | G3 | Given an issued link, when it is opened, then it shows the record; when it is opened again, or after 600 s unopened, then it answers 404 with "This link has already been used or has expired." Given two requests for the same account, then the two links differ. |
| FR-9 | (withdrawn 2026-12-16) Opening the link shows the whole record as Databricks returns it (id, secret, secret hash, status, create / update / expire time) plus the service account name, client id and email. | Should | G1 | Given a fresh link, when opened, then the page lists those ten fields. |
| FR-10 | (withdrawn 2026-12-16) When a step fails (Databricks lookup or creation, database, storage of the secret), the reviewer gets a plain explanation in the thread and no link. | Should | G1 | Given Databricks is unreachable, when a reviewer asks, then the reply says the lookup or the secret creation failed, and no link is posted. |
| FR-11 | When the bot approves a data access request for a service principal (PRD-002), and when this approval created or reactivated the principal, or when no record says credentials were stored for it, or when the recorded expiry of the stored secret has passed (amended 2026-12-16 after the first version: the existence of the principal does not decide, a record of stored credentials does), it creates a new secret for that principal and stores the credentials in the Databricks secret scope `service-principal-credentials`: key = the principal's display name, value = the credentials as JSON, overwriting any value under that key. Otherwise it leaves the stored secret alone. A stored secret is never reused to answer anyone, and the bot never reads the scope. The scope is created beforehand by a workspace admin; the bot does not create it. Added 2026-12-16. | Must | G3 | Given an approval that creates `svc-jane@example.com`, then the scope holds a key of that name whose value is the JSON of a newly created secret. Given a later approval for the same email while the principal is active and the recorded expiry has not passed, then the key is unchanged and no new secret is created. Given the principal was deactivated by a cancel and a new approval reactivates it, then the key holds a different secret. Given an active principal with no record of stored credentials, or whose recorded expiry has passed, then the approval writes the key and records the new expiry. Given the write failed, then the next approval writes it. |
| FR-12 | Reviewers and admins cannot ask the agent to show a service principal's credentials: the `generate_service_principal_secret` tool and the one-time view link no longer exist. Added 2026-12-16. | Must | G3 | Given a reviewer or an admin asks the agent for a secret, then the agent has no tool that shows one, and none is created or shown. |
| FR-13 | The bot's database stores no credentials, encrypted or not. The table keeps only a pointer to each service principal (its Databricks id and display name), whether it is active as the bot last saw it, and when the stored credentials expire (the expiry time Databricks returned when it created the secret; no secret; none recorded means none stored). Whether the principal exists and is active is decided from Databricks, read by the stored id instead of by listing every principal; a row whose principal is gone is dropped. Secrets cached before 2026-12-16 are dropped, not moved. Added 2026-12-16 (existence source decided the same day). | Must | G3 | Given the table, then no column holds a secret. Given a cached principal, then the approval reads it by its id and makes no listing of principals for the lookup. Given a row whose principal was deleted in Databricks, then the approval creates it again. |

## 8. Non-functional requirements

| ID | Requirement | Target | How measured |
|---|---|---|---|
| NFR-1 | (withdrawn 2026-12-16) Authorisation: a refused request (FR-2, FR-3, FR-4, FR-5) has no side effect. | 0 secrets created in Databricks, 0 stored records changed, 0 links issued for refused requests. Reads (the eligibility lookup) are allowed. | Automated test per refusal reason (none exists today, see RFC-003 risks); compare Databricks's secret list and the stored record before and after in a manual run. |
| NFR-2 | Credential exposure: the secret's plaintext is held only where the feature needs it. | 0 occurrences in Slack messages, thread history, text sent to the language model, and application logs. Stored copies are never readable without the key. (Amended 2026-12-16: the stored copy is the record in the scope, FR-11; the database holds none.) | Test that the tool's reply and the saved history contain no secret value; inspect the stored row; search a log sample. |
| NFR-3 | (withdrawn 2026-12-16) One-time view and link lifetime. | A link yields the record at most once; it expires after 600 s (`SECRET_LINK_TTL_SECONDS`). Of N simultaneous opens of one link, exactly 1 gets the record. | Concurrent HTTP test against the receiver; request after 600 s. |
| NFR-4 | Retention of stored secrets. | (open) Today a stored secret stays until the same service account needs a new one: nothing deletes expired or unused rows. No limit is defined, no one owns the number. (Amended 2026-12-16: the stored secret is the key in the scope; an approval overwrites it and nothing deletes it.) | Query the stored rows' expiry times; owner to set the target (Q3). |
| NFR-5 | Degradation when a system is down: no link without a secret that exists; no secret shown twice; the reviewer is told. | See the table below this section. | Fault-injection test per row of the table (none exists today). |
| NFR-6 | Run time: a request finishes within the mention job's limit of 600 s (`job_timeout` in `receiver/app.py`); each call to Databricks times out after 30 s. | Typical duration: unknown (open: owner of the bot to set one once measured). | Job duration in the queue; worker logs. |
| NFR-7 | Capacity and load on Databricks: at most 1 new secret per service account while a valid one is stored; service principals are found among at most 2000 in the workspace (20 pages of 100, `SCIM_MAX_PAGES` x `SCIM_PAGE_SIZE`). | As stated. Expected request volume: unknown (open). | Count of secrets created per service account in Databricks; logged warning when the lookup hits the page cap. |
| NFR-8 | Auditability: who asked and when can be told afterwards. | The Slack thread shows the asker and the link. The stored record keeps who triggered the creation of the current secret, not who was handed it again. Anything stronger: (open, Q4). | Read the thread and the stored record. |
| NFR-9 | Accessibility, localisation, language-model cost: not affected. | The feature is a Slack text reply and a plain-text web page, English only, like the rest of the bot. It adds no language-model call of its own beyond the agent turn that was already running. | n/a |

Behaviour when a system is down (NFR-5), as the code does today:

| System | Where | What happens |
|---|---|---|
| Databricks, during service principal lookup or secret creation | FR-5, FR-6 | Error message in the thread, no link, nothing stored. |
| Supabase (the eligibility lookup) | FR-3 | Error message in the thread, no link. |
| Supabase (reading the stored secret) | FR-6 | The agent run fails and the reviewer gets the bot's generic "I ran into an error, please try again" reply; no link. Asking again retries. |
| Supabase (writing the stored secret) or the encryption key missing, after the secret was created in Databricks | FR-6, FR-10 | Error message in the thread, no link. That secret exists in Databricks, was never shown and is not stored, so it is lost (RFC-003 risk R1). |
| Redis, when the link is created | FR-8 | The agent run fails with the generic error reply, no link is posted; asking again reuses the stored secret. |
| Redis, when the link is opened | FR-8 | The page errors (HTTP 5xx), the secret is not consumed, and the reviewer can retry until the link expires. |
| Slack (posting the reply) | FR-1 | The job fails and the queue retries it (up to 3 times); the whole agent run repeats, so a new link is made and the earlier one expires unopened after 600 s. |

From 2026-12-16 the rows about the link, Redis and the stored secret describe the withdrawn behaviour.

## 9. Success metrics

| Metric | Baseline | Target | By when | Source |
|---|---|---|---|---|
| Secret requests served per month | unknown: no counter exists; adding one is not required by any FR | (open) | (open) | Slack threads or worker logs |
| Share of requests served from a stored secret rather than a new one | unknown: not logged | (open) | (open) | Not collected today |
| Time for a reviewer to get a secret, before and after the bot | unknown: never measured | (open) | (open) | Survey of reviewers |
| Secrets posted in plaintext in Slack by the bot | unknown: never audited; the code posts only a link | 0 (follows from G3 and NFR-2) | continuous | Search of bot messages |

## 10. Dependencies, rollout and timeline

Depends on the Databricks workspace (service principal lookup, secret creation), Supabase, Redis, Slack, and on the bot's receiver being reachable at the public address used in the link. Already implemented and closed by default (FR-4): an administrator of the bot's database turns it on per bot by configuring channels and reviewers. Detail: [RFC-003](../rfc/RFC-003-service-principal-secrets.md). No milestones remain for the first version. Rollout of the 2026-12-16 change: a workspace admin creates the scope `service-principal-credentials` and lets the bot's identity write to it before the new image runs (owner: not recorded). The order of the migration and the image is for the RFC to settle, because the image running today reads the column the migration drops. RFC-003 is revised in the pull request that carries the code.

## 11. Risks

| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|
| The link is posted in the channel and works for whoever opens it first, not only the requester | unknown | H (a live credential) | Link works once and expires in 600 s; decision on binding it is Q2 | (open) |
| A secret is created in Databricks but the bot fails to store it or hand it out; it is never shown and keeps counting as active | unknown | M | Retry; clean-up by hand in Databricks | (open) |
| A replaced or revoked secret keeps working (no revocation, no reconciliation) | unknown | M | Out of scope today (Q6, Q7) | (open) |
| Stored secrets are kept without a retention limit, and cannot be read again if the key is lost or rotated | unknown | M | Q3, Q8 | (open) |
| No automated tests cover the feature | n/a | M | Add tests with the next change to it | (open) |

## 12. Decisions

- D1: Eligibility reuses the same per-bot, per-channel reviewer configuration as data access requests, with its own request type, instead of a second mechanism. Reason: one place to configure who may do what. Alternatives: a separate permission store (not recorded as weighed; the old design only says it avoided "inventing a second one"). It is worth revisiting if a third differently shaped capability wants to reuse the configuration.
- D2: The requester's own reviewer status is the whole authorisation: no form, no second approver, nothing pending. Reason: the old design says a secret is a single synchronous step. Alternatives: the approver flow of data access requests (deliberately not copied).
- D3: The secret is never posted in Slack; the bot gives a one-time link it serves itself. Reason: a posted credential would stay in Slack history and exports. Alternatives: a third-party "burn after reading" service (the design says the link does the same job "without ever handing the secret to a third party"); posting the value in the thread (ruled out by the goals; not recorded as a weighed option).
- D4: A still-valid secret is handed out again rather than a new one made every time, which means the bot keeps the secret itself. Reason: Databricks shows a secret's value only when it is created, and (per the old design and `architecture.md`) caps the active secrets of a service principal. The cap's number is not in the repo (see the assumption in section 13). Alternatives: create a new secret on every request. (Superseded 2026-12-16 by D10.)
- D5: A service account is identified by its bare email, and the stored secret is per email, shared by all bots of the workspace. Reason: the same service principal is requested through more than one bot, and a service principal that is deleted and recreated for the same email gets a new client id. Alternatives: per bot and email, or per client id; both were tried first and dropped (recorded in the old design's discussions).
- D6: Every request gets a new link, even when the secret is reused. Reason: a previously issued link is never reused. Alternatives: none recorded.
- D7: The view link has no Slack signature check or login; it relies on being unguessable, single-use and short-lived. Reason: a person opens it in a browser, so Slack cannot sign it. Alternatives: none recorded.
- D8 (2026-12-16, requested by hungnguyen): credentials are stored in the Databricks secret scope `service-principal-credentials` (key: display name, value: JSON), not in the bot's database. The table in the database stays as a cache of which principals exist (FR-13). Reason: not recorded.
- D9 (2026-12-16, requested by hungnguyen): reviewers and admins can no longer ask the agent for credentials; the feature is shut down (FR-12). Reason: not recorded.
- D10 (2026-12-16, requested by hungnguyen; rule decided the same day): the agent re-creates the secret and overwrites the key in the scope when the approval created or reactivated the principal, or when no record says credentials were stored for it or the recorded expiry has passed (the expiry time Databricks returned when it created the secret, kept in the bot's table; no secret); it does not write otherwise. The decision rests on what the approval did and on that record, not on whether the principal exists: the bot cannot read the scope, and a retry after a failed write would otherwise find the principal and never store anything. An approval therefore renews an expired secret, but a secret revoked in Databricks before its expiry is not noticed (the bot never reads the scope or asks Databricks about the secret): the data team renews it by hand, or a cancel and a new approval does.
- D11 (2026-12-16, answers of hungnguyen): secrets cached before the change are dropped, not moved; a workspace admin creates the scope and the bot does not; a cancel marks the principal inactive in the cache and leaves its key in the scope (PRD-002 FR-34).

## 13. Open questions and assumptions

- (open) Q1: Who owns this product (priorities, who may be a reviewer)? - owner: to be named by the team, needed by: n/a
- (withdrawn 2026-12-16: no link) Q2: The link is visible to everyone in the thread and works for whoever opens it first. Is that acceptable, or must it open only for the requester (or in a private message)? - owner: the data team that sets who may hold service-principal secrets, needed by: unknown
- (open) Q3: How long may a stored secret remain after it expires or is replaced, and who deletes it? Nothing deletes it today. - owner: security owner of the workspace, needed by: unknown
- (open) Q4: Is the Slack thread plus the creator recorded with the stored secret enough of an audit trail, given that a reuse records nobody? - owner: security owner of the workspace
- (open) Q5: What is the expected number of requests, and an acceptable duration for one? - owner: bot owner
- (open) Q6: Should a new secret revoke the one it replaces in Databricks? (Raised 2026-12-16: every write creates a new secret, D10, so active secrets accumulate.) Today the old one keeps working until it expires ("out of scope for now" in `architecture.md`). - owner: security owner of the workspace
- (withdrawn 2026-12-16: nothing is handed out) Q7: Should the bot check a stored secret against Databricks, so a secret revoked there is not handed out? ("out of scope for now" in `architecture.md`.) - owner: security owner of the workspace
- (closed 2026-12-16: the bot no longer encrypts secrets, D8) Q8: What should happen when the key protecting stored secrets is rotated? Today every stored secret becomes unreadable and the request fails until the stored record is removed by hand. - owner: security owner of the workspace
- (withdrawn 2026-12-16: no link) Q9: Does Slack fetch the link when it is posted (a link preview) and so use up the single view? The code does not set any option about previews; this was not verified in a real workspace. - owner: whoever administers the Slack app
- (withdrawn 2026-12-16: no link) Q10: Is the public address in the link always https in production? The code does not check; if it is unset the link reads `None/secrets/...`. - owner: whoever deploys the bot
- (open) Q11: Secrets cached before 2026-12-16 are dropped and a secret is created only on approval (D10, D11), so existing service principals have no key in the scope until their next approval, which writes one because no record says credentials were stored (D10). Is a one-off step wanted to fill it sooner, or does the data team handle them? - owner: data platform owner
- (closed 2026-12-16) Q12: FR-13's first wording ("no principal lookup is made in Databricks") could not hold at approval: the approval needs the principal's live groups and lists all principals for the pull request's snapshot anyway. Decided by hungnguyen: Databricks decides existence, the table is a pointer read by id; FR-13 amended.
- (open) Q13: A display name with `+` (accepted by the form, PRD-002 FR-22) may not be a key of the scope, and the failure shows only after the secret was created. Refuse it before creating anything, or accept the loss? - owner: data platform owner. Note 2026-12-16: Databricks's put-secret reference lists a key as letters, digits, dashes, underscores and periods (no `@`), but hungnguyen wrote a key `svc-hung.test236@xx.com` in a real workspace, accepted and confirmed by `databricks secrets list-secrets service-principal-credentials` (2026-12-16), so the key stays the display name (FR-11). The `+` and the 128-character limit have not been tried
- (open) Q14: When the secret step fails, RFC-011 assumes the request stays pending and is approved again (each retry adds an active secret, Q6). The alternative is to approve with a warning and leave the secret to the data team. - owner: bot maintainers
- (assumption) Overview and goals: reviewers lose time on the Databricks console or ticket route today, and Slack history is a real exposure. Both come from the old design's "Business Impact" section, which cites no measurement. - confirm with: the original author and the reviewers
- (assumption) Databricks caps the active secrets of a service principal (the reason for D4). Stated in the old design and `architecture.md`, not verified here, the number is unknown. - confirm with: whoever administers the Databricks workspace
- (assumption) The people who configure reviewers and channels (FR-4) are trusted to do so correctly; no tool checks them. - confirm with: the team

## 14. Revision log

| Date | Change | Findings or reason |
|---|---|---|
| 2026-12-07 | First version, written from the existing RFC and the code | Retrofit to the PRD-first workflow. Requirements were checked against `agent/service_principal_secrets/tools.py`, `receiver/app.py`, `common/configs.py` and the migrations, not copied from the RFC. Two claims of the old RFC did not match the code (see RFC-003 "Implementation notes") |
| 2026-12-16 | Reviewer-facing request and one-time link withdrawn (FR-1 to FR-6, FR-8 to FR-10, G1, G2, G4, NFR-1, NFR-3, Q2, Q7, Q9, Q10; Q8 closed); added FR-11 to FR-13, D8 to D11 and Q11; NFR-2, NFR-4, Q6 and section 10 amended. Status stays Approved; requested by hungnguyen. RFC-003 not yet revised | Instructions of 2026-12-16: secrets stored in the Databricks scope `service-principal-credentials`; the database keeps only a principal cache; reviewers and admins cannot ask for credentials; the agent re-creates and overwrites the key |
| 2026-12-16 | FR-11, FR-13, D10 aligned with two answers of hungnguyen: the secret is written when the approval created or reactivated the principal or no record says credentials were stored (not on every approval, and not on whether the principal exists); Databricks decides existence and the table is a pointer. Q6 and Q11 reworded, Q12 closed. Status stays Approved; RFC-011 aligned | Review of RFC-011 |
| 2026-12-16 | FR-11, FR-13, D10: the table also records when the stored secret expires (from Databricks's reply to the creation), so an approval renews an expired secret; a secret revoked before its expiry is still not noticed. Status stays Approved; requested by hungnguyen | Review of RFC-011 (risk R9) |
