# RFC-003: Service principal secrets through a reviewer check and a one-time view link

*Reviewer-gated generation of Databricks service-principal OAuth secrets, handed off via a one-time view link instead of posted in Slack*

| | |
|---|---|
| Status | Superseded by RFC-011 |
| Authors | hung@100xteam.ai |
| Reviewers | n/a, implemented before the review process; reviewers are not recorded |
| Created | 2026-09-13 |
| Review deadline | n/a (implemented) |
| Serves | [PRD-003](../prd/PRD-003-service-principal-secrets.md) FR-1 to FR-10, NFR-1 to NFR-9 |
| Depends on | none |
| Supersedes | none |
| Size | Standard |

The old header also gave the Slack channel `#data-nerd` where the design was discussed.

## 1. Summary

A reviewer needs a Databricks service principal's OAuth secret, and a secret posted in Slack would stay readable there. This RFC records the design: a single synchronous agent tool checks that the requester is a configured reviewer in a configured channel, finds the service principal, reuses a stored still-valid secret or creates one, and posts only a link that the bot's receiver serves exactly once. The main trade-off is that the bot has to keep the secret itself (encrypted) to reuse it, because Databricks shows a secret's value only at creation.

## 2. Context

Reviewers can ask the bot to generate a Databricks service-principal OAuth client secret from a Slack conversation, without going into the Databricks UI or filing a ticket. Unlike the data access request flow, this is a single, synchronous step: no form, no separate approver. The requester themselves must already be a configured reviewer, checked before anything is created. The bot verifies the service principal exists, reuses a still-valid previously generated secret if one is stored, or creates a new one and stores it, then hands the result back through a one-time view link rather than posting it as plaintext in the channel.

This document describes the implementation as built: the eligibility check, why the secret has to be stored at all, and the one-time hand-off that stands in for a third-party "burn after reading" service. The need is in [PRD-003](../prd/PRD-003-service-principal-secrets.md).

Claims from the old "Business Impact" section, kept here as claims and not as measured facts (the PRD records them as assumptions):

- It removes the manual Databricks-console workflow for issuing a service-principal secret.
- It keeps a live credential out of Slack's own message history, where it would sit indefinitely, readable by anyone with channel access or export/audit tooling.
- It avoids unnecessary secret churn: Databricks caps how many active secrets a service principal can hold, so reusing a still-valid one keeps the bot from exhausting that budget. The cap's number is not in the repo.

Requirements the old document stated, and where the PRD carries them:

- The service account must be a well-formed email address, checked first, so malformed input is rejected before any lookup (FR-2).
- The requester must already be a reviewer for this request type in the channel they asked in. This is checked before any Databricks call and before anything is written (the check itself reads the database), so an ineligible request has no side effects (FR-3, NFR-1).
- Databricks returns a secret's plaintext only once, at creation. Honouring "return it if still valid" is only possible by storing that plaintext ourselves, encrypted at rest (FR-6).
- The hand-off link must work exactly once: a reload, a second person with the link, or two requests racing each other must never both see the secret (FR-8).
- The service account is identified the way the rest of the bot identifies service principals, by its bare email address, not its Databricks display name (FR-5).
- A reuse of a stored secret still produces a brand-new, single-use link (FR-8).

## 3. Goals and non-goals

### Goals

- Let a configured reviewer generate a Databricks service-principal OAuth secret for a given service account, entirely from Slack (PRD G1).
- Restrict this strictly to reviewers, per bot and channel, reusing the eligibility mechanism of data access requests rather than a second one (G2).
- Never let the secret's plaintext land in a Slack message or the bot's own conversation history (G3).
- Return the existing secret if it is still valid, rather than rotating it on every request (G4).

### Non-goals

- Creating service principals (that is the data access request flow, RFC-002).
- Revoking the secret a new one replaces, and reconciling the stored status against Databricks (see section 9).
- A history of past secrets.
- Binding the link to the requester (section 9, R2).
- A user interface or agent tool for configuring reviewers.

## 4. Proposal

### 4.1 Overview

One agent tool, `generate_service_principal_secret(service_account)` (category `secrets`), runs in the worker. It checks the email, the per-bot channel and reviewer configuration, and that the service principal exists; it takes a stored secret or creates one; it puts the full record in Redis under a fresh random token with a short TTL and posts a link. The receiver serves `GET /secrets/{token}` and reads and erases the record in one atomic step.

```mermaid
sequenceDiagram
    participant Reviewer
    participant Slack
    participant Bot as bot backend
    participant Database
    participant Databricks
    participant Cache as short-lived cache

    Reviewer->>Slack: asks the bot for a secret for a service account
    Slack->>Bot: forwards the message
    Bot->>Database: checks the requester is a reviewer, authorized in this channel
    Bot->>Databricks: verifies the service principal exists

    Bot->>Database: checks for a still-valid cached secret
    alt cached secret is still valid
        Bot->>Bot: decrypts the cached secret
    else no valid cached secret
        Bot->>Databricks: requests a new OAuth secret
        Bot->>Database: stores the new secret, encrypted
    end

    Bot->>Cache: stores the full record under a fresh one-time token
    Bot->>Slack: posts a one-time view link

    Reviewer->>Slack: clicks the link
    Slack->>Bot: opens the link directly (a browser request, not a Slack payload)
    Bot->>Cache: atomically reads and erases the record
    Bot->>Reviewer: shows the record once
```

Repo fit, in the order of `.claude/rules/planning-docs.md` "Fitting the repo":

1. **Layer placement.** Legacy layout, not migrated: `src/agent/service_principal_secrets/{tools.py,store.py}` (handler and Supabase store together), `src/agent/access_control/principals.py` (service principal lookup), `src/connectors/databricks/service_principal_secrets.py` (the create call), `src/common/crypto.py`, and the route in `src/receiver/app.py`. Under [layered-architecture.md](../../.claude/rules/layered-architecture.md) "Existing code", the target is `service_principal_secrets/{presentation,core,infra}/` with ports for the secret store, the principal directory, the secret issuer and the link store. A migration is its own change with no behaviour change.
2. **Service boundaries.** The worker runs the tool; the receiver serves the link. `GET /secrets/{token}` is the third documented exception to the receiver's "verify and enqueue" rule in `architecture.md` (section 4.2). The scheduler is not involved.
3. **Stable contracts.** The Redis key `secret_link:{token}` and its JSON payload (shared by worker and receiver, so change both in one rollout), the URL path `/secrets/{token}`, the table `service_principal_secrets`, the request type string `service_principal_secret` in `access_request_categories`.
4. **Data.** V5 created the table, V6 made it workspace-wide (section 4.3). The `CLAUDE.md` Data Models entry exists.
5. **Agent surface.** Tool `generate_service_principal_secret`, category `secrets`, in `AgentConfigs.TOOLS`. It is not in `ToolPolicy.READ_ONLY_TOOLS`, so after a run has read channel content the tool is neither offered nor run (`tests/agent/test_dispatch.py` asserts this). It is gated by channel and reviewer membership, not by `admin_users`. A scheduled question has no requester, so it is refused. Agent skill: `12_service_principal_secrets.md`.
6. **Configs and env.** `SECRET_ENCRYPTION_KEY` and `SECRET_LINK_BASE_URL` in `common/configs.py`, `.env.example`, `docker-compose.yml` (passed to the worker only) and the `ansible-infra` repo. `AgentConfigs.SECRET_LINK_TTL_SECONDS = 600`.
7. **Security and privacy.** Section 6.
8. **Rollout.** Section 7.

### 4.2 Components and data flow

**Entry point (worker).**

- A reviewer asks the bot for a secret in a Slack thread; the agent loop recognises this as a secret-generation request (skill 12) and resolves the service account from the message.
- The service account is validated as a well-formed email (`AccessControlConfigs.EMAIL_PATTERN`) before anything else; a malformed value gets a plain refusal with no database or Databricks access.
- Eligibility is checked next: the `access_request_categories` row for this bot and the request type `service_principal_secret` must exist and list the channel, and the requester must be on its reviewer list. Either failure gets a plain refusal before any Databricks call and before anything is written. The lookup itself is a database read; if it fails, the reply is an error message.
- There is deliberately no second, separate-approver step. Unlike a data access request, the requester's own reviewer status is the whole authorisation; there is no form and nothing pending afterwards.

**Service principal lookup.**

- The service principal is looked up by its bare email, with the same function the rest of the bot uses (`principals.find_service_principal_by_email`: a SCIM `ServicePrincipals` listing, matched on `displayName` = `svc-<email>`, case-insensitive). If none exists, the request is refused before any secret is created or stored, with guidance on how to get one.
- The listing reads up to `SCIM_MAX_PAGES` x `SCIM_PAGE_SIZE` = 20 x 100 service principals and logs a warning at the cap, so a workspace with more than about 2000 would not find the rest.

**Secret caching.**

- Because Databricks returns a secret's plaintext only once, at creation, returning an existing still-valid secret is only possible because the bot stored that plaintext itself, encrypted (`common/crypto.py`, Fernet), the first time it was created.
- A stored secret is valid only if its recorded status is exactly `ACTIVE` and its expiry is in the future; anything else makes the bot request a new secret from Databricks (`connectors/databricks/service_principal_secrets.py::create_secret`, a workspace-level proxy, 30 s timeout) and replace the stored row in place. No history is kept of secrets that were rotated away.
- The store is keyed by the service account's bare email alone, one row per email, shared across all bots in the workspace, not by `client_id`, since a service principal can be deleted and recreated (getting a new `client_id`) for the same email.

**One-time hand-off.**

- Whether the secret came from the store or was just created, the full record is written to Redis as JSON under `secret_link:{token}`, where the token is `secrets.token_urlsafe(32)`, with TTL `SECRET_LINK_TTL_SECONDS` (600 s), and a link `{SECRET_LINK_BASE_URL}/secrets/{token}` is returned to the agent and posted as a plain message (no button, there is no form).
- The record is Databricks' response (`id`, `secret`, `secret_hash`, `status`, `create_time`, `update_time`, `expire_time`) plus `service_account`, `client_id` and `email`.
- A reuse still gets a new token and link each time; a previously issued link is never reused.
- `GET /secrets/{token}` in `receiver/app.py` does an atomic Redis `GETDEL`. A hit returns the record as indented JSON, `text/plain`; a miss returns 404 "This link has already been used or has expired." A second open of the same link (a reload, a forwarded link, two people racing) always finds nothing. This is the same "opens exactly once" guarantee a third-party burn-after-reading note service would give, without handing the secret to a third party.
- This link is opened directly by a person's browser rather than delivered as a Slack payload, so there is no Slack signature to check. This one endpoint is deliberately unauthenticated and relies on the token being unguessable, single-use and short-lived. It reads no Supabase or Databricks.

### 4.3 Interfaces and data model

Tool: `generate_service_principal_secret(service_account: string)`, required, a bare email such as `braiden.haas@example.com`. It returns text for the agent to relay: the link, or a refusal or error.

Link: `GET {SECRET_LINK_BASE_URL}/secrets/{token}`, 200 with the JSON record or 404.

Redis: `secret_link:{token}`, listed in `architecture.md` "Redis Key Conventions".

Table (V5, `bot_id` dropped and `email` made unique in V6):

```mermaid
erDiagram
    bots ||--o{ access_request_categories : "owns"
    access_request_categories }o..o{ service_principal_secrets : "matched at request time by bot + type — no stored link"

    service_principal_secrets {
        uuid id PK
        text service_account "svc-prefixed display name"
        text client_id
        text email "bare address — the unique lookup key"
        text dbx_secret_id
        text secret_hash
        bytea secret_encrypted "Fernet-encrypted plaintext"
        text status
        timestamp dbx_create_time
        timestamp dbx_update_time
        timestamp dbx_expire_time
        text requested_by
        timestamp created_at
        timestamp updated_at
    }
```

| Field | Description |
| --- | --- |
| id | Unique identifier |
| service_account | Databricks' svc-prefixed display name for the service principal |
| client_id | The service principal's Databricks application/client ID. Not unique: a service principal can be deleted and recreated for the same email, getting a new client_id |
| email | The bare address identifying the service principal. The actual lookup key, unique across the table |
| dbx_secret_id | Databricks' own identifier for this secret |
| secret_hash | Databricks' hash of the secret, kept alongside the encrypted value for reference |
| secret_encrypted | The secret's plaintext value, encrypted at rest. Never stored or logged unencrypted |
| status | The secret's status as last reported by Databricks (e.g. ACTIVE) |
| dbx_create_time / dbx_update_time / dbx_expire_time | Timestamps as reported by Databricks at creation |
| requested_by | Slack user who triggered the creation of the currently stored secret (not updated on a reuse) |
| created_at / updated_at | Standard record timestamps (`updated_at` by the shared trigger) |

The table has no `bot_id`: it is shared across every bot in the workspace, since the same service principal can be requested through more than one of them. Eligibility reuses the existing `access_request_categories` table (a new request type value, not a new table): the same bot / channel / reviewer mapping that gates data access requests also gates this capability, matched fresh at request time rather than through any stored reference.

External systems touched:

- **Slack**: posting the one-time link as a plain message.
- **Databricks**: identity lookup for the service principal (SCIM), and OAuth secret creation against the workspace-level secrets endpoint, with the workspace PAT.
- **Redis**: holds the one-time hand-off record only. It is not the durable record of the secret (that is the encrypted database row) and holds no history; once a token is read, or its TTL passes unread, the record is gone.
- **Supabase**: eligibility rows and stored secrets.

### 4.4 Failure behaviour

| Failure | What happens | Recovery |
|---|---|---|
| Malformed email, ineligible channel, non-reviewer, no category row, scheduled run, unknown service principal | Plain refusal in the thread; nothing created or stored | The reviewer fixes the input or an administrator configures the capability |
| Eligibility lookup (Supabase) fails | Error message with the exception text; no link | Ask again |
| Service principal lookup (Databricks SCIM) fails | Error message with the exception text; no link | Ask again |
| Reading the stored secret (Supabase) fails | Not caught by the tool: the agent run fails and `reply_to_mention` posts its generic "I ran into an error" reply; no link | Ask again |
| Creating the secret (Databricks) fails | Error message; nothing stored; no link | Ask again |
| Storing the new secret fails, or `SECRET_ENCRYPTION_KEY` is unset, after Databricks created it | Error message; no link. The secret exists in Databricks, was never shown and is not stored: an orphan that counts against the active-secret cap (R1) | Remove it by hand in Databricks |
| Decrypting a stored secret fails (key rotated or changed) | Error message; no link. Every stored secret fails the same way, and no fresh secret is minted | Remove the stored row so the next request creates one (R4) |
| Redis fails when writing the link | Not caught by the tool: generic error reply, no link. The secret is already stored, so asking again reuses it | Ask again |
| `SECRET_LINK_BASE_URL` unset | The link reads `None/secrets/<token>` and is useless; the record sits in Redis until the TTL | Set the variable (R5) |
| Redis fails when the link is opened | The route raises (HTTP 5xx); `GETDEL` did not run, so the record is not consumed | Open the link again before the TTL |
| The response is lost after `GETDEL` | The secret is not shown and the link is dead | Ask again: the stored secret is reused and a new link made |
| Slack fails when posting the reply | The job fails and the queue retries it (up to 3); the agent run repeats and makes a new link; the earlier one expires unopened | None needed |
| The mention job runs too long | The queue stops it at 600 s (`job_timeout`) | Ask again |

## 5. Alternatives considered

The old document records no formal comparison. The options below are taken from its own text; where it names no alternative, the row says "not recorded at the time". Dates and deciders of each choice are not recorded either.

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: bot-served one-time link, secret stored encrypted for reuse (this RFC) | Link to the receiver, atomic read-and-erase; stored secret reused while valid | No third party sees the secret; no plaintext in Slack; no churn | The bot holds a decryptable copy of the secret; the key's loss or rotation breaks reuse (R4); the link is not bound to the requester (R2) | Chosen: it gives the one-time guarantee without a third party and allows reuse |
| B: third-party "burn after reading" service | The bot pushes the secret to an external note service and posts its link | No view endpoint to run | Hands a live credential to a third party | Recorded in the old text: this mechanism "stands in for" it "without ever handing the secret to a third party". No other evaluation recorded |
| C: post the secret in the Slack thread | Reply with the value | Simplest | The credential stays in Slack history and exports, readable by anyone with channel access or audit tooling | Not recorded as weighed. The old goals rule it out ("never let the secret's plaintext land in a Slack message") |
| D: create a new secret on every request, store nothing | No stored copy of any secret | No decryptable secret at rest; no key to manage | Active secrets pile up, and Databricks caps them per service principal (the old text; number unknown) | Recorded: "avoids unnecessary secret churn" |
| E: a separate approver step like data access requests | Form, pending row, approve / reject | A second pair of eyes | Slower, more moving parts | Recorded as deliberate: "no second, separate-approver step". The requester's reviewer status is the authorisation |
| F: store keyed by bot and email, or by client id | Narrower or different cache key | n/a | The same service principal is requested through several bots, and `client_id` changes when it is recreated | Recorded in the old discussions: both were tried first and dropped for email alone (V6) |
| G: a separate table for who may request secrets | Its own eligibility store | Not coupled to data access | A second mechanism to configure | Not recorded as weighed; the old text says it reuses `access_request_categories` and notes this is "worth revisiting" if a third capability wants it |

## 6. Cross-cutting concerns

| Concern | Impact and handling |
|---|---|
| Security | The tool refuses unless the email is well-formed, the channel is configured, and the requester is a listed reviewer (PRD FR-2, FR-3, NFR-1). A scheduled question has no requester (`user_id` is `None`) and so is never in the reviewer list. The tool is not read-only: after channel content was read in a run it is neither offered nor run, so text in a channel cannot ask the agent for a secret. The secret never enters the tool's reply (only the link), so it does not reach the language model, the thread or the saved history (FR-7, NFR-2). Stored secrets are Fernet-encrypted; the key is `SECRET_ENCRYPTION_KEY` from the environment, never Supabase. The link token is 32 random bytes, single-use through atomic `GETDEL`, valid 600 s. Gaps: the link is posted in the channel and opens for whoever uses it first (R2); `SECRET_LINK_BASE_URL` is not checked for https (R5); error replies include the exception text, which for a Databricks error includes the response body (no secret in it, but internal detail); the unauthenticated `/secrets/{token}` route has no rate limit (the token's size makes guessing impractical). Slack link previews were not verified (R3). Write access to `access_request_categories` decides who may get secrets, and to the stored table and the key decides who can read them |
| Privacy and compliance | Personal data: the service account email (an employee's address) and the Slack user id of the requester (`requested_by`). A stored secret stays until replaced; nothing deletes expired or unused rows (R6, PRD Q3). No regional rule is recorded |
| Reliability | Single points of failure are Redis (link) and the receiver (view), Supabase and Databricks. Failure behaviour is in section 4.4. No target is recorded: PRD NFR-5 and NFR-6 state behaviour and the 600 s job bound only |
| Observability | Failures are logged with `log.exception`. A successful issue is not logged: the Slack thread shows who asked and the link, and the stored row keeps the requester of the last creation, not of a reuse (PRD NFR-8, Q4). No metric counts requests, reuses or creations (PRD section 9) |
| Performance and capacity | One SCIM listing (up to 20 pages, 30 s each) per request, at most one create call (30 s). One Redis write and one `GETDEL`. At most one new secret per service account while a valid one is stored. Expected volume: unknown, no load test |
| Cost | No language-model call of its own. Databricks calls as above. Redis and Supabase use is negligible. No cost figure recorded |
| Compatibility | Worker and receiver share the key `secret_link:{token}` and its payload, so a change goes out to both together. Links in flight when a deploy happens may be lost (10 minutes at most). The tool name is matched in `AgentConfigs.TOOLS` and `dispatch_tool` |

## 7. Migration and rollout

Shipped in code but adopted closed: no migration seeds a `service_principal_secret` row in `access_request_categories` (V3 seeds only `table_row_filter_access`), so every request is refused ("not available in this channel") until an administrator of the database inserts a row for the bot with its channels and reviewers. Enabling it for a bot is a data change only; no deploy.

Order for a fresh environment:

1. Set `SECRET_ENCRYPTION_KEY` and `SECRET_LINK_BASE_URL` for the worker (and in `ansible-infra`), and make the receiver reachable at that address. Verify: the worker starts; the base URL serves `/healthz`.
2. Apply the migrations V5 and V6 (CI does it on merge to `master`). Verify: the table has a unique `email` and no `bot_id`.
3. Sync agent skills (`make skills-sync`, so skill 12 exists), then roll out the image.
4. Insert the `access_request_categories` row (`request_type = 'service_principal_secret'`, `channel_ids`, `reviewers`). Verify: a reviewer in that channel gets a link; a non-reviewer is refused.

Rollback: delete or empty the `access_request_categories` row: every request is refused at once and no code rollback is needed. Rolling the image back also removes the tool and the route. Rollback does not delete Databricks secrets: every secret already created keeps working in Databricks until it expires, the stored rows stay in the table (encrypted), and dropping the table loses the stored copies, so the next request creates a new secret while the old one stays valid. Links already issued expire within 600 s. The point of no return is the first secret created and shown: from then on a live credential exists outside the bot.

## 8. Acceptance criteria

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | Given a reviewer in a configured channel and an existing service principal, when they ask by email, then the thread gets a reply with a `{base}/secrets/{token}` link and a note that it works once and for 10 minutes; the reply and the thread contain no secret value | PRD-003 FR-1, FR-7, NFR-2 |
| AC-2 | Given `not-an-email`, when any user asks, then the reply says it is not a valid email address and no Databricks secret or stored row is created | PRD-003 FR-2, NFR-1 |
| AC-3 | Given a channel not configured for the capability, when a reviewer asks, then the reply says it is not available in this channel; no secret is created and no link is issued | PRD-003 FR-3, NFR-1 |
| AC-4 | Given a configured channel and a user not on the reviewer list, when they ask, then the reply says only configured reviewers can generate secrets; no secret is created and no link is issued | PRD-003 FR-3, NFR-1 |
| AC-5 | Given a scheduled question that asks for a secret, then the request is refused and nothing is created | PRD-003 FR-3, NFR-1 |
| AC-6 | Given a run that has already read channel content, when it asks for a secret, then the tool is refused and nothing is created | PRD-003 FR-3, NFR-1 |
| AC-7 | Given a bot with no configured row, when a reviewer asks, then the reply says it is not available in this channel; after the row is inserted, with no deploy, the same request succeeds | PRD-003 FR-4 |
| AC-8 | Given an email with no service principal, when a reviewer asks, then the reply says none was found and names the data access request and the data team as next steps; nothing is created | PRD-003 FR-5 |
| AC-9 | Given a valid stored secret, when a reviewer asks for it, then the opened record has the same `id` as before and the service principal has no new secret in Databricks; asking through another bot gives the same `id` | PRD-003 FR-6, NFR-7 |
| AC-10 | Given a stored secret that is not `ACTIVE` or is past its expiry, when a reviewer asks, then the opened record has a new `id` and the next request reuses it | PRD-003 FR-6 |
| AC-11 | Given a fresh link, when it is opened twice, then the first answer is 200 with a JSON record holding `id`, `secret`, `secret_hash`, `status`, `create_time`, `update_time`, `expire_time`, `service_account`, `client_id`, `email`, and the second is 404 "This link has already been used or has expired." | PRD-003 FR-8, FR-9, NFR-3 |
| AC-12 | Given a fresh link, when 20 requests open it at the same moment, then exactly one gets 200 | PRD-003 FR-8, NFR-3 |
| AC-13 | Given a link left unopened for more than 600 s, when it is opened, then the answer is 404 | PRD-003 FR-8, NFR-3 |
| AC-14 | Given two requests for the same service account with a valid stored secret, then the two links differ and both show the same `id`, each once | PRD-003 FR-8, FR-6 |
| AC-15 | Given Databricks is unreachable, when a reviewer asks, then the reply says that the lookup or creation failed and no link is posted; given Redis is unreachable when a link is opened, then the answer is a server error and the link works once Redis is back, within 600 s | PRD-003 FR-10, NFR-5 |
| AC-16 | Given a stored row, when it is read directly from the database, then no value in it shows the secret in readable form | PRD-003 NFR-2 |
| AC-17 | Given a secret just created for a request by user U, then the stored row's `requested_by` is U and the thread shows who asked | PRD-003 NFR-8 |

Release checklist (needs a person or another machine):

- [ ] Open a posted link in a real Slack workspace and confirm that Slack does not fetch it before the reviewer does (R3). Owner: whoever administers the Slack app.
- [ ] Confirm `SECRET_LINK_BASE_URL` is https in each environment (R5). Owner: whoever deploys the bot.

PRD-003 NFR-4 (retention) and NFR-6 (run time) have no criterion here: NFR-4 has no target yet (PRD Q3) and NFR-6 is bounded by the queue's job timeout, not by a behaviour at an interface.

## 9. Risks and open questions

| Item | Type | Owner | Needed by |
|---|---|---|---|
| R1: a secret created in Databricks that then fails to be stored (database error, unset or wrong `SECRET_ENCRYPTION_KEY`) is lost and counts against the active-secret cap. The creation happens before the encryption and the write | risk | (open) | unknown |
| R2: the link is posted in the channel and works for whoever opens it first; it is not bound to the requester (PRD Q2) | risk | (open) security owner of the workspace | unknown |
| R3: Slack link previews may fetch the link and use up the single view; no option is set and it was not verified (PRD Q9) | open | whoever administers the Slack app | unknown |
| R4: if the encryption key is rotated or lost, every stored secret becomes undecryptable, and no re-encryption or fallback exists: the request fails instead of creating a fresh one (PRD Q8) | risk | (open) | unknown |
| R5: `SECRET_LINK_BASE_URL` is not validated: unset gives the link `None/secrets/...`, and http is not refused (PRD Q10) | risk | whoever deploys the bot | unknown |
| R6: stored secrets are never deleted, not even expired ones, and there is no history of replaced ones (PRD Q3) | risk | (open) | unknown |
| R7: rotation does not revoke the replaced secret in Databricks; it keeps working until it expires. May be the right behaviour (nothing holding it breaks), but a "rotate my secret" request does not invalidate what it rotates away from. "Out of scope for now" in `architecture.md` (PRD Q6) | open | (open) | unknown |
| R8: the stored status and expiry are never reconciled with Databricks: a secret revoked there is still handed out until its recorded expiry. "Out of scope for now" in `architecture.md` (PRD Q7) | open | (open) | unknown |
| R9: `access_request_categories` was built for data access requests and is now used by a second capability; revisit if a third, differently shaped one wants it | open | (open) | unknown |
| R10: the feature has no automated tests of its own: `tests/agent/test_dispatch.py` only checks that the tool is not read-only, and nothing tests the tool handler, the store or `GET /secrets/{token}`. The acceptance criteria above are not covered | risk | (open) | unknown |
| R11: the service principal lookup lists at most about 2000 service principals (20 pages of 100), then logs a warning | risk | (open) | unknown |

## 10. Decision

- Outcome: Accepted
- Date: 2026-09-13 (the old header's date; the first commit of the feature is the same day)
- Approved by: not recorded (this RFC was written after the feature shipped; see Revision log)
- Deciders: not recorded. The old header names only the author, hung@100xteam.ai
- Rationale: see section 5, option A. The old document states the reasons in "Requirements" (no plaintext in Slack, one-time view, reuse because Databricks shows a secret once)
- Dissent: none recorded
- PRD requirements updated: none (PRD-003 was written afterwards, from this RFC and the code)

## 11. Implementation notes

This document was retrofitted on 2026-12-07 from the old design document and checked against the code. Where the old text and the code disagreed, the text was changed to match the code:

1. **No seeded eligibility row.** The old "Rollout Plan" said "the seeded eligibility record for this request type starts with no authorized channels and no reviewers". No migration inserts a row for `service_principal_secret` (V3 seeds only `table_row_filter_access`; V10 mentions the table in a comment only). The capability is closed because the row does not exist, and an administrator has to insert it. Section 7 now says so.
2. **The eligibility check reads the database.** The old text said the check happens "before any database or Databricks call" and "with no Databricks or database access at all". The check is a read of `access_request_categories`. What holds is that nothing is written and Databricks is not called before it. The email check does come before any database access.
3. **The record has three more fields than Databricks returns.** The old text said the record has "the same shape Databricks itself returns". The record is Databricks' seven fields plus `service_account`, `client_id` and `email`.
4. **"Short expiry"** is 600 s (`AgentConfigs.SECRET_LINK_TTL_SECONDS`), now stated.
5. **Failure behaviour was missing** and is added from the code (section 4.4): an unreadable store or a failed Redis write is not caught by the tool and gives the generic error reply; a secret created before a failed store is lost (R1); an unset `SECRET_LINK_BASE_URL` gives a broken link (R5); the lookup is capped at 20 pages of 100 (R11).
6. **Required environment** (`SECRET_ENCRYPTION_KEY`, `SECRET_LINK_BASE_URL`, worker only) was not in the old document and is added to the rollout.
7. **Scheduled runs and untrusted reads** were not discussed. A scheduled question has no requester and is refused; after channel content has been read the tool is not offered. Added to section 6.
8. **Outdated comment in code, not changed here:** the V5 migration's header comment says "One row per bot+service_account". V6 replaced that with one row per email and dropped `bot_id`; this document follows V6.
9. **Old "Discussions" became risks** R4 to R9 in section 9; the old requirement bullets moved to section 2, and "Business Impact" became unmeasured claims in section 2.

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-07 | Reorganised into the RFC template; added alternatives, cross-cutting concerns, failure behaviour, rollback, acceptance criteria and implementation notes; corrected the text where it differed from the code | Retrofit to the PRD-first workflow (PRD-003) |
| 2026-12-16 | Status set to `Superseded by RFC-011`; the text above is not changed and describes the feature as it was built. It stays in force until RFC-011 is implemented and released | RFC-011 accepted (PRD-003 reworked) |
