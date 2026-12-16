# RFC-011: Service principal credentials stored in a Databricks secret scope on approval; the reviewer-facing secret request shut down

*An approval of a service-principal request creates the principal's secret and writes it to a Databricks secret scope; nobody is shown it through the bot*

| | |
|---|---|
| Status | Accepted |
| Authors | hungnguyen |
| Reviewers | approved by hungnguyen (2026-12-16). Others needed and not recorded as having reviewed: the data platform owner (owns the principals and the consumers of the credentials), a workspace admin (creates the scope and its access list), the security owner of the workspace (this moves live credentials to a new store), the bot maintainers |
| Created | 2026-12-16 |
| Review deadline | n/a (accepted the day the review closed) |
| Serves | [PRD-003](../prd/PRD-003-service-principal-secrets.md) FR-7, FR-11, FR-12, FR-13, NFR-2, NFR-4 (as amended 2026-12-16, `Approved` by hungnguyen); [PRD-002](../prd/PRD-002-data-access-request-form.md) FR-34, FR-35, NFR-14 (added 2026-12-16, `Approved` by hungnguyen) |
| Depends on | [RFC-002](RFC-002-data-access-request-form.md) (the approval it adds a step to), [RFC-010](RFC-010-data-access-request-cancel.md) (the cancel that must keep the cache current) |
| Supersedes | [RFC-003](RFC-003-service-principal-secrets.md), once this RFC is `Accepted` (RFC-003 stays `Implemented` until then). It also amends RFC-002: the approval of a service-principal request gains a step (section 4.2) |
| Size | Standard (15 acceptance criteria) |

## 1. Summary

RFC-003 lets a reviewer ask the agent for a service principal's secret and view it once through a link, which makes the bot keep an encrypted copy of every secret so it can reuse one. PRD-003 now withdraws that: nobody can ask the bot for a credential, and the bot instead, when an approval of a service-principal request created or reactivated the principal or no record says credentials were stored for it or the recorded expiry has passed, creates a new secret and writes it to the Databricks secret scope `service-principal-credentials` (key: display name, value: the JSON record), overwriting the key. This RFC removes the tool, the link, the route and the encrypted table, adds that step to the approval, and keeps a small table in the bot's database as a pointer to each principal and a record of when the stored credentials expire. The main trade-offs are that each secret written adds an active Databricks secret that nothing revokes, and that a secret revoked in Databricks before it expires is not noticed (R1, R9).

## 2. Context

Facts, from the code (layer-first paths):

- `service/access_control/review.py::_approve` runs `_preflight` (every read that can refuse), then `_resolve_principal`, then `_publish` (opens or updates the ticket's pull request and, last, marks the request `approved`). `_resolve_principal` for a service-principal request calls `service_principals.find_or_create_service_principal` (lists up to 2000 principals through SCIM, finds `svc-<email>`, creates it or reactivates it), records ownership, and `add_to_groups`, which skips the groups the principal's SCIM resource already lists.
- `_publish` also lists every service principal again (`format_service_principals_snapshot(service_principals.list_service_principals())`) for the pull request's snapshot file, so an approval already makes that listing once however `find_or_create` looks the principal up.
- `service/access_control/cancel.py` deactivates the principal with `service_principals.deactivate_service_principal(row.service_principal_id)`.
- `infra/clients/databricks/service_principal_secrets.py::create_secret(service_principal_id)` returns `id`, `secret`, `secret_hash`, `status`, `create_time`, `update_time`, `expire_time`; the secret value appears only in that response.
- RFC-003's pieces today: the agent tool `generate_service_principal_secret` (category `secrets`, `AgentConfigs.TOOLS`, `api/dispatch.py`, `api/service_principal_secrets.py`), `service/service_principal_secrets.py`, `infra/db/service_principal_secrets.py` (table `service_principal_secrets`, `secret_encrypted bytea`), `shared/crypto.py` (used only there), the receiver route `GET /secrets/{token}`, the Redis key `secret_link:{token}`, `Configs.SECRET_ENCRYPTION_KEY`, `Configs.SECRET_LINK_BASE_URL`, `AgentConfigs.SECRET_LINK_TTL_SECONDS`, the agent skill `12_service_principal_secrets.md`, and `access_request_categories` rows of type `service_principal_secret`.
- A bot's `settings.skills` that names a skill missing from the table is harmless: `load_system_prompt` keeps only the names that exist.
- Databricks secret scopes: a key is written with `POST /api/2.0/secrets/put` (`scope`, `key`, `string_value`), which overwrites an existing key and needs WRITE or MANAGE on the scope. A key may hold letters, digits, `-`, `_`, `@` and `.`, at most 128 characters. (assumption: from Databricks's documentation, not verified in this workspace.)
- Latest migration is V24.

Need: PRD-003 FR-11 to FR-13 and PRD-002 FR-34, FR-35.

## 3. Goals and non-goals

### Goals

- An approval of a service-principal request that created or reactivated the principal, or finds no record of credentials stored for it or the recorded expiry has passed, leaves a new secret in the scope, under the display name, as the JSON record; an approval of an active principal whose recorded expiry has not passed leaves the key alone (PRD-003 FR-11, PRD-002 FR-35).
- The secret appears nowhere else: not in the reply, thread, history, model input, pull request or logs (PRD-003 FR-7, NFR-2).
- No way to ask the bot for a credential (PRD-003 FR-12), and no credential in the bot's database (FR-13).
- A cache of principals in the bot's database is kept in step with approve and cancel (PRD-002 FR-34).
- A failed secret step leaves the request pending and the reviewer told (PRD-002 NFR-7; PRD-003 Q14 is open).

### Non-goals

- Reading the scope back, reusing a stored secret, or renewing a secret that expires while its principal stays active (PRD-003 D10).
- Revoking the Databricks secret an overwrite replaces (PRD-003 Q6).
- Creating the scope or its access list from the bot (PRD-003 D11).
- Moving the secrets cached before the change (PRD-003 D11, Q11).
- Changing the advisory notes of a submission (`service/access_control/submission.py` keeps its own principal lookup).

## 4. Proposal

### 4.1 Overview

The approval gains one step between resolving the principal and publishing the pull request: when the approval created or reactivated the principal, or the table has no expiry recorded for it or the recorded expiry has passed, create a secret, build the record, write it to the scope and record its expiry. The step runs before `_publish` so a failure leaves the request pending (as every failure before `_publish` does) and nothing published. The old feature is deleted. A new table `service_principals` replaces `service_principal_secrets` as the bot's cache of principals: one row per email with the Databricks id, display name, client id, an active flag and the time credentials were last stored, and no secret.

```mermaid
sequenceDiagram
    participant Reviewer
    participant Bot as worker (approval)
    participant DB as bot database
    participant Dbx as Databricks
    participant Scope as secret scope
    participant GH as GitHub

    Reviewer->>Bot: approve <id>
    Bot->>Bot: _preflight (reads, refusals)
    Bot->>DB: row for the email (Databricks id, credentials expiry)?
    Bot->>Dbx: read the principal by id (no row or 404: list, find or create, reactivate)
    Bot->>Dbx: add to groups
    Bot->>DB: record principal, active
    alt created or reactivated now, no expiry recorded, or expiry passed
        Bot->>Dbx: create a new secret for the principal
        Bot->>Scope: put key svc-<email> = JSON record (overwrites)
        Bot->>DB: record the secret's expiry
    end
    Bot->>GH: open or update the ticket's pull request
    Bot->>DB: mark the request approved
    Bot->>Reviewer: approved, PR link (no secret)
```

Repo fit, in the order of `.claude/rules/planning-docs.md` "Fitting the repo":

1. **Layer placement.** `domain/access_control/service_principal_credentials.py` (pure: the record and its fields), `AccessControlConfigs` (the scope name, the new replies), `domain/access_control/errors.py` (`CredentialStoreError`). `infra/clients/databricks/secrets.py` (`put_secret`) and `scim.py` (`get_service_principal(id)`), `infra/db/service_principals.py` (the cache). `service/access_control/service_principal_credentials.py` (the step: create, build, put), `service_principals.py` (cache reads and writes), `review.py` and `cancel.py` (call them). No `api/` module and no port: the services call `infra` directly, as the surrounding `service/access_control` modules already do, and their tests patch it where it is looked up. Deleted: `api/service_principal_secrets.py`, `service/service_principal_secrets.py`, `infra/db/service_principal_secrets.py`, `shared/crypto.py`, the `secrets` category, the dispatch branch and the tool schema.
2. **Service boundaries.** The worker runs the step inside the approval job. The receiver loses `GET /secrets/{token}`, the third documented exception to "verify and enqueue"; `architecture.md` says so. The scheduler is not involved.
3. **Stable contracts.** Retired: the Redis key `secret_link:{token}` (a key in flight expires within 600 s), the URL path `/secrets/{token}`, the tool name, the request type `service_principal_secret` of `access_request_categories` (rows stay, unused). RQ job paths, the button `value` and the options snapshot are unchanged.
4. **Data.** V25 creates `service_principals`; V26 drops `service_principal_secrets` (section 7). The `CLAUDE.md` Data Models entry changes with them.
5. **Agent surface.** The tool `generate_service_principal_secret` is removed from `AgentConfigs.TOOLS` and with it the category `secrets`; nothing is added. The agent skill `12_service_principal_secrets.md` is deleted (`make skills-sync` removes the row) and `.claude/rules/skills.md` is updated.
6. **Configs and env.** `AccessControlConfigs.CREDENTIAL_SCOPE = "service-principal-credentials"`. Removed: `Configs.SECRET_ENCRYPTION_KEY`, `Configs.SECRET_LINK_BASE_URL`, `AgentConfigs.SECRET_LINK_TTL_SECONDS`, from `.env.example`, `docker-compose.yml` and the `ansible-infra` repo. No new env var.
7. **Security and privacy.** Section 6.
8. **Rollout.** Section 7.

### 4.2 Components and data flow

**The secret step** (`service/access_control/service_principal_credentials.py::store_credentials`). Called from `_approve` after `_resolve_principal` returns a `_Resolved` with a `service_principal_id` (a service-principal request) and before `_publish`. `_Resolved` gains a flag, `changed_now`, set from the `changed` list `_resolve_service_principal` already keeps for `before_change`. The step runs when `changed_now` is true or the row has no `credentials_expire_time` or it is not in the future; otherwise it does nothing. It calls `databricks.create_secret(service_principal_id)`, builds the record with the pure function in `domain` (the ten fields: Databricks's seven plus `service_account` = the display name, `client_id` = the principal's `applicationId`, `email`), serialises it to JSON, and calls `put_secret(scope, display_name, json)`. It never logs or returns the value; it logs the request id, the principal id and the secret id. After a successful put it writes `credentials_expire_time` (the `expire_time` of Databricks's reply to the creation) on the row (a failure of that write is logged: the next approval writes another secret, the safe side). A request for a user (not a service principal) skips the step. Nothing is read from the scope, so the decision rests on what the approval did and on the row, not on whether the principal exists: a retry after a failed put finds the principal but no recorded expiry, and writes. Approvals for one email are serialised by `decision_lock`, so two cannot both see no recorded expiry.

**Failure of the put.** `put_secret` turns an HTTP error or a transport failure into `CredentialStoreError` with a message built from the status and Databricks's `error_code` only, never from the request, so it cannot hold the value. `_approve` catches it and returns a reply (the credentials could not be stored, a workspace admin has to check the scope, the request is still pending). A failure of `create_secret` is not caught: like every other Databricks failure in the approval it propagates and the job fails, as before.

**The cache and the principal lookup.** `service_principals` holds one row per email: `databricks_id`, `display_name`, `client_id`, `active`, `credentials_expire_time`. `find_or_create_service_principal` reads the row first. With a row, it reads the principal by its id (`scim.get_service_principal`, one call that returns the live `active` and `groups` the approval needs) instead of listing up to 2000 principals; a 404 drops the row and falls back to the listing. With no row it lists, as today, finds, creates or reactivates, and writes the row. After the principal is settled (found active, created or reactivated) the row is written active; `cancel.py` writes it inactive after it deactivates the principal. A failure to write the row is logged and does not fail the approval or the cancel, because nothing trusts the row's `active` flag: the approval reads the live resource. This is PRD-003 FR-13 as amended on 2026-12-16 (Q12, decided by hungnguyen: Databricks decides existence, the table is a pointer). Skipping Databricks altogether would leave the approval without the principal's groups (every requested group would be added blindly: whether Databricks accepts adding an existing member is not verified) and with a stale "active" it could never see; and `_publish` lists the principals once anyway (alternatives, section 5).

**Removals.** The tool, its handler, service, table module, `crypto`, the skill, the route, the Redis key and the three settings go in the same change as the step, so there is never a state with a tool that reads a table the migration dropped (section 7 orders the table's drop last).

### 4.3 Interfaces and data model

Databricks call: `POST {host}/api/2.0/secrets/put` with `{"scope": "service-principal-credentials", "key": "svc-<email>", "string_value": "<JSON>"}`, bearer = the workspace PAT, timeout 30 s. The scope is created beforehand by a workspace admin, and the bot's identity needs WRITE on it (assumption: a WRITE-only identity can put and cannot read; confirm at the release checklist).

The value, JSON, ten keys: `id`, `secret`, `secret_hash`, `status`, `create_time`, `update_time`, `expire_time`, `service_account`, `client_id`, `email`.

Migration `V25__service_principals.sql` (additive; the old table and the running image are untouched):

```sql
create table if not exists public.service_principals (
    email text not null,
    display_name text not null,
    client_id text not null,
    databricks_id text not null,
    active boolean not null default true,
    credentials_expire_time timestamp with time zone,
    created_at timestamp with time zone not null default now(),
    updated_at timestamp with time zone not null default now(),
    constraint service_principals_pkey primary key (email)
);
-- plus the shared _set_updated_at() trigger
```

No backfill: a row is written the first time an approval settles the principal, with no `credentials_expire_time`, so the first approval after the change writes the key. `V26__drop_service_principal_secrets.sql` drops the old table and is merged only after the new image runs everywhere (the V22 pattern). `CLAUDE.md` "Data Models": the `service_principal_secrets` entry is replaced by `service_principals`.

### 4.4 Failure behaviour

| Failure | What happens | Recovery |
|---|---|---|
| Cache read (Supabase) fails | Logged; the lookup lists principals instead | None needed |
| Cached id no longer exists in Databricks (404) | The row is dropped; the lookup lists, creates or reactivates and writes a new row | None needed |
| Cache write fails, after approve or cancel | Logged; the approval or cancel goes on (the flag is not trusted) | The next approval rewrites the row |
| Writing `credentials_expire_time` fails after a successful put | Logged; the key is in the scope but no expiry is recorded | The next approval writes another secret and records its expiry (R1) |
| Approval of an active principal whose recorded expiry has not passed | No secret step; the key is left as it is | None needed |
| `create_secret` fails (Databricks) | The job fails as for any Databricks failure in the approval; request pending; nothing written to the scope or GitHub | Approve again |
| `put_secret` fails (scope missing, no WRITE, Databricks down) | Reply says the credentials could not be stored; request pending; no pull request. The secret just created exists in Databricks, was never stored and stays active until it expires | Admin fixes the scope; approve again, which creates another secret (R1) |
| Display name Databricks refuses as a key (for example an email with `+`) | `put_secret` fails as above, after the secret was created | R3 |
| Pull request fails after the secret step | Request pending; the scope already holds the new secret | Approve again: one principal, the key overwritten, one pull request (RFC-002 retry safety) |
| Slack fails when posting the reply | The job is retried and the approval repeats; another secret is created | None needed (R1) |
| A cancel | Deactivates the principal as before, marks the cache row inactive; the key in the scope is untouched | None |

## 5. Alternatives considered

Where the secret lives:

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: scope, write-only, written when created, reactivated, not yet stored or expired (this RFC) | Create a secret on those approvals, put it in the scope, record its expiry, never read | The bot holds no copy and no key; needs only WRITE; Databricks's access control governs readers; a retry or an older principal still gets credentials; no churn on approvals that change nothing | One new active secret per write, none revoked (R1); a secret revoked before its expiry is not noticed (R9) | Chosen: PRD-003 D8, D10 |
| A2: write on every approval | Always create and overwrite | No marker to keep | A new active secret per approval, whether or not anything changed | Chosen first, replaced by hungnguyen on 2026-12-16 |
| A3: write only when the approval created or reactivated the principal | No stored-time column | Simplest rule | A failed write is never retried, and principals that existed before the change never get credentials | Not chosen |
| B: scope, with reuse | Read the key, reuse a still-valid secret | Fewer active secrets | The bot needs READ, so a bot compromise exposes every secret; more code | Not chosen (PRD-003 D10) |
| C: keep the encrypted table and the tool | RFC-003 as built | Nothing to migrate | The bot holds decryptable secrets and a key; credentials pass through Slack links | Withdrawn by PRD-003 D9 |
| D: Supabase Vault | Store the secret in Vault | Already used for bot tokens | The bot's database holds the secrets; consumers are in Databricks and would need another path | Not chosen: PRD-003 FR-13 says the database holds none |

How the cache is used by the approval:

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: pointer by id (this RFC) | Row maps email to Databricks id; the approval reads the principal by id, lists only on a miss or a 404 | Live `active` and groups; a stale row cannot skip a reactivation; one call instead of a 20-page listing | Still one Databricks call per approval | Chosen by hungnguyen on 2026-12-16 (PRD-003 Q12): the approval needs live groups and state |
| B: trust the row | A row saying active skips Databricks | Meets FR-13 as first written | No groups to skip the ones already added (adding an existing member is unverified); a stale "active" skips a needed reactivation; `_publish` lists principals anyway, so the saving is one listing | Not chosen by hungnguyen on 2026-12-16 |
| C: no cache | Keep the listing | Nothing to keep in step | Contradicts PRD-002 FR-34 and PRD-003 FR-13 | Not chosen |

## 6. Cross-cutting concerns

| Concern | Impact and handling |
|---|---|
| Security | The secret exists in the worker's memory between `create_secret` and `put_secret` and nowhere else: not in the reply, history, model input, pull request or logs; error text is built from status and `error_code`. The scope name is a constant and the key comes from a validated email, so no user input chooses the scope. Anyone who can read the scope can read every secret in it, notebooks and jobs included, so its access list is the real authorisation (PRD-003 NFR-2; a workspace admin sets it, the bot has WRITE only). The agent can no longer be asked for a credential, which closes the route that a channel's text could have used. Removing `/secrets/{token}` removes the one unauthenticated endpoint. The approval path calls no language model. A bot compromise can overwrite keys (WRITE) but not read them |
| Privacy and compliance | Employee emails appear in key names, visible to whoever can list the scope. The secrets leave the bot's database (the encrypted column is dropped with V26). Retention: a key stays until the next approval overwrites it; nothing deletes it (PRD-003 NFR-4, Q3) |
| Reliability | New dependency of the approval: the scope. When it is down or missing no service-principal request can be approved (section 4.4). The cache is optional: losing it falls back to the listing |
| Observability | Log lines at INFO: request id, principal id, secret id, scope name, outcome; a warning when a cached id was gone. No metric exists for secrets created |
| Performance and capacity | The approval adds two Databricks calls (create, put), 30 s each, inside the 600 s mention job. A cached principal replaces a listing of up to 20 pages by one GET. Active secrets per principal grow by one per write until the earlier ones expire; Databricks caps them (number unknown) and an approval fails at the cap (R1) |
| Cost | No model call. Two small Databricks calls per approval |
| Compatibility | Old links stop working (they lived 600 s). The tool name leaves `AgentConfigs.TOOLS`; chat history holds text only, so nothing in flight references it. `access_request_categories` rows of the old type remain, unused. Bots whose `settings.skills` name the deleted skill are unaffected (section 2) |

## 7. Migration and rollout

1. A workspace admin creates the scope `service-principal-credentials` and gives the bot's identity WRITE on it. Verify: the bot's identity can put a throwaway key and cannot read it back; remove the key. Until this is done every service-principal approval fails at the secret step. Rollback: none needed.
2. Apply V25 (`db-migrate` runs it on merge to `master`). Verify with `make db-migrate-info`. Additive, so the running image is unaffected. Rollback: drop the table.
3. Release the image (worker and receiver; the scheduler is unchanged) and `make skills-sync` (removes skill 12). Verify in staging with a throwaway request: approve, check the key in the scope holds a new secret id and the reply holds none; approve again and check the key is unchanged; cancel, check the row is inactive and the key remains, then approve again and check the id changed. Rollback: redeploy the previous tag: its tool and route come back and still work, because the old table exists until step 5; secrets created meanwhile exist only in the scope.
4. Remove `SECRET_ENCRYPTION_KEY` and `SECRET_LINK_BASE_URL` from `.env.example`, `docker-compose.yml` and `ansible-infra`, once no running image reads them. Rollback: restore them.
5. When the new image runs everywhere, merge V26, which drops `service_principal_secrets`. Rollback: not possible: the encrypted secrets are gone (they were to be dropped anyway, PRD-003 D11).

Point of no return: step 5. Existing principals have no key in the scope until their next approval (PRD-003 Q11).

## 8. Acceptance criteria

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | Given an approval of a service-principal request for `jane@example.com`, then the scope holds a key `svc-jane@example.com` whose value is JSON with the ten fields and a new secret id | PRD-003 FR-11; PRD-002 FR-35 |
| AC-2 | Given a later approval for the same email while the principal is active and its recorded expiry has not passed, then the key is unchanged and no new secret exists in Databricks | PRD-003 FR-11 |
| AC-3 | Given a cancel and then a new approval that reactivates the principal, then the key holds a different secret id | PRD-003 FR-11 |
| AC-4 | Given an active principal whose row has no recorded expiry (one that existed before the change, or whose write failed) or whose recorded expiry has passed, when it is approved, then the key is written and the new expiry recorded | PRD-003 FR-11 |
| AC-5 | Given any approval, when the reply, the thread, the conversation history, the model's input, the pull request and the application logs are read, then none contains the secret value | PRD-003 FR-7, NFR-2; PRD-002 FR-35 |
| AC-6 | Given an approval of a request for a user (not a service principal), then nothing is written to the scope | PRD-003 FR-11 |
| AC-7 | Given the scope is missing or the bot has no WRITE, when a reviewer approves, then the reply says the credentials could not be stored, the request is still pending and no pull request is opened and no expiry is recorded | PRD-002 NFR-7 |
| AC-8 | Given any user, when the tools offered to the agent are listed, then none returns a service-principal secret, and `GET /secrets/<token>` answers 404 | PRD-003 FR-12 |
| AC-9 | Given the database after V26, then no table or column holds a secret, encrypted or not | PRD-003 FR-13 |
| AC-10 | Given an approval settles a principal, then the cache has a row for the email marked active with its Databricks id | PRD-002 FR-34 |
| AC-11 | Given a cancel deactivates the principal, then the cache row is inactive and the key in the scope is unchanged | PRD-002 FR-34, FR-35; PRD-003 D11 |
| AC-12 | Given a cached row whose principal was deleted in Databricks, when a request for that email is approved, then the principal is created again, the row holds the new id, and the approval succeeds | PRD-003 FR-13; PRD-002 FR-34 |
| AC-13 | Given the cache cannot be read or written, when an approval or a cancel runs, then it completes as it would without the cache | PRD-002 FR-34 |
| AC-14 | Given an approval that fails after the secret step, when it is approved again, then there is one principal, one pull request, and the key still holds the secret of the first attempt, with no second secret created | PRD-002 FR-14, NFR-6 |
| AC-15 | Given a cached active principal, when its email is approved, then the principal is read by id and no listing is made for the lookup (the pull request's snapshot listing is separate) | PRD-003 FR-13 |

Release checklist (needs a person or another machine):

- [ ] The scope exists and its access list holds the bot's identity with WRITE and only the people or groups the security owner approved. Owner: workspace admin (not recorded).
- [ ] A WRITE-only identity can put a key (overwriting an existing one) and cannot read it. Owner: not recorded.
- [ ] `ansible-infra` no longer sets the two removed variables. Owner: not recorded.
- [ ] V26 is merged only after the image runs everywhere. Owner: not recorded.

## 9. Risks and open questions

| Item | Type | Owner | Needed by |
|---|---|---|---|
| R1: every write adds an active Databricks secret and nothing revokes the replaced one; a retry after a failed step, or a failed write of the expiry, adds another, and the cap per principal (number unknown) can block approvals (PRD-003 Q6) | risk | security owner of the workspace | before release |
| R2: closed on 2026-12-16: PRD-003 FR-13 was amended to the pointer design (Q12, decided by hungnguyen) | closed | n/a | n/a |
| R3 (PRD-003 Q13): a display name that Databricks refuses as a key (an email with `+`, which the form accepts, PRD-002 FR-22) fails after the secret was created. A pure check before `create_secret` would refuse it with nothing created; the approved PRD has no requirement for it (removed as unnecessary on 2026-12-16), so it is PRD-003 Q13, not part of this design | open | data platform owner | before release |
| R4 (PRD-003 Q14): failure of the step leaves the request pending (assumption from PRD-002 NFR-7); approving with a warning instead is possible (PRD-003 Q14) | open | bot maintainers | before release |
| R5: existing principals have no key in the scope until their next approval, which writes one because their row has no recorded expiry (PRD-003 Q11 asks whether a one-off step should do it sooner) | open | data platform owner | before release |
| R6: a WRITE-only identity might not be able to overwrite a key; unverified | open | workspace admin | before release |
| R7: anyone who can read the scope can read every secret (PRD-003 NFR-2) | risk | security owner of the workspace | before release |
| R8: no automated tests cover the step; tests are written with the code (`tests/service/access_control/`, `tests/infra/clients/databricks/`, `tests/infra/db/`) | risk | bot maintainers | with the code |
| R9 (PRD-003 D10): a secret revoked in Databricks before its recorded expiry is not noticed, because the bot never reads the scope or asks Databricks about the secret; workloads that use it fail until the data team renews it or a cancel and a new approval does | risk | data platform owner | before release |

## 10. Decision

- Outcome: Accepted
- Date: 2026-12-16
- Approved by: hungnguyen, 2026-12-16. No other reviewer is recorded; the data platform owner, a workspace admin and the security owner (section header) have not reviewed it. No cold read was done (no clean-context reader was available)
- Deciders: hungnguyen
- Rationale: see section 5: option A of the first table (a write-only scope, written when the approval created or reactivated the principal, or no expiry is recorded, or it has passed) and option A of the second (the table is a pointer, Databricks decides existence). Both were chosen by hungnguyen on 2026-12-16
- Dissent: none recorded
- PRD requirements updated: PRD-003 FR-11, FR-13, D10 and PRD-002 FR-34, FR-35 were aligned with the design before acceptance (revision logs of both). Accepted with R3 and R4 (PRD-003 Q13, Q14) still open, as assumptions, to be settled before release

## 11. Implementation notes

- The code was merged (#44) without V26, as section 7 says. V26 (`V26__drop_service_principal_secrets.sql`) is its own change, merged after the image runs everywhere. The RFC stays `Accepted` until the release checklist is done.
- The Supabase pointer's failures are one domain error, `PrincipalCacheError` (raised by `infra/db/service_principals.py`, caught by the services), so no service imports the database driver. Every pointer read or write that fails is logged and the approval or cancel goes on.
- A pointer whose principal answers with another display name than `svc-<email>` is treated like a 404: the row is dropped and the listing decides. Not in the first draft; it costs nothing and stops a reused id from pointing at a stranger's principal.
- The expiry the store step reads is used only when the row's `databricks_id` is the principal's current id; a row of another id counts as "none stored".
- Key charset: Databricks's put-secret reference lists a key as letters, digits, dashes, underscores and periods, so `svc-<email>` should be refused for its `@`. A write of `svc-hung.test236@xx.com` to a real workspace was accepted and shows in `databricks secrets list-secrets service-principal-credentials` (hungnguyen, 2026-12-16), so the key stays the display name. A `+`, or a key over 128 characters, is untried (PRD-003 Q13).
- A reactivated principal keeps the same Databricks id, so its row kept the expiry of its old secret: a write that failed after the reactivation would have been skipped by the retry (the principal is then active, `changed_now` false, the old expiry valid). The expiry is now cleared before the reactivation (`find_or_create_service_principal`), and that clearing must succeed: a `PrincipalCacheError` there stops the approval before anything changes. This is the one pointer write that is not best-effort.
- Each pointer query runs in a transaction with `statement_timeout` 5 s and `lock_timeout` 3 s set by `set_config(..., true)` (a startup `options` parameter is refused by Supabase's pooler), and the connection gives up after 5 s, so a hung or locked query is cancelled and the caller carries on without the pointer.
- A failed write must not leave a usable principal. A principal this attempt created or reactivated is deactivated again (and its row marked inactive) before the approval replies, because a reactivated one may still hold secrets that have not expired, and a rejection or cancel of a pending request would not clean it up. The groups are added after the credentials are stored, not in the resolve step, so a failed attempt adds none (the bot has no call to remove a member). A principal the attempt did not change is left as it was.
- Every failure of the store step undoes the change, not only a refused write: `create_secret` now raises `CredentialStoreError` too (the action and the HTTP status or error type, no body), and any other exception deactivates the principal and is re-raised. Whether the request owns the principal is `_Resolved.owned`: this attempt changed it, or the request is flagged `service_principal_provisioned` with the recorded id equal to the principal's, so a retry after a cleanup that itself failed still cleans up, while a principal that was already active and is not marked for the request is left alone.
- The undo is itself guarded: a failed deactivation is logged and not raised, so the reviewer still gets the reply of the failure that caused it, with a warning that the principal may still be active (and any other exception is re-raised as it was). It is skipped when another approved service-principal request for the same email uses the principal (the test the cancel uses), so a retry of a failed request cannot switch off a principal another request relies on.
- The group step is inside the same guard as the store step: a group lookup or update that fails after the credentials were stored deactivates an owned principal before the error propagates (a retry reactivates it and stores another secret). Groups already added stay, the bot cannot remove a member.
- Only a refusal of the write (4xx) revokes the secret just created. A timeout, a lost connection or a 5xx (`CredentialStoreUncertainError`) may have stored it, and revoking would leave the key pointing at a dead credential, so that secret stays valid and the retry overwrites the key (another active secret is the price, R1).
- A secret created but not written to the scope is revoked at once (`delete_secret`, `DELETE .../credentials/secrets/{secret_id}`, best effort: a failed revoke is logged and the write error is the one returned), so repeated failures do not pile up active secrets (R1 for that path). The path of that DELETE is taken from the Databricks SDK's proxy API and is not tried against a workspace yet. Secrets replaced by an expiry or a reactivation are still not revoked, and no bounded retention is built.
- The write goes after the principal is resolved, before the groups are added and before the pull request, in `review._approve`, not inside `_resolve_service_principal`, so a failed write leaves a reply and not an exception.

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-16 | First draft | PRD-003 and PRD-002 changes of 2026-12-16 (approved by hungnguyen) |
| 2026-12-16 | Aligned with two answers of hungnguyen: the secret is written when the approval created or reactivated the principal or no stored time is recorded (new column `credentials_stored_at`; alternatives A2 and A3 added; AC-2 to AC-4 added, ACs merged to 15; R9 added); Databricks decides existence and the table is a pointer (R2 closed); citations to PRD-003 corrected (D10, FR-13, NFR range) | Review of the draft |
| 2026-12-16 | The column is `credentials_expire_time`, the expiry Databricks returned at creation, replacing `credentials_stored_at`: an approval also writes when the recorded expiry has passed (AC-2, AC-4, R9 reworded) | hungnguyen's answer to the question about R9 |
| 2026-12-16 | Status Accepted; Decision filled; the needed-by of R3 and R4 moved from "before accept" to "before release" | Approval by hungnguyen |
| 2026-12-16 | Implementation notes added from the code | Implementation |
| 2026-12-16 | Implementation notes: key charset, expiry cleared before a reactivation, query time limits | Code review findings; hungnguyen's test of a key with `@` |
| 2026-12-16 | Implementation notes: a failed write deactivates again a principal the attempt changed; groups added after the credentials | Code review finding |
| 2026-12-16 | Implementation notes: every store failure deactivates an owned principal; an unstored secret is revoked | Code review findings |
| 2026-12-16 | Implementation notes: the undo is guarded and skipped for a principal another approved request uses | Code review findings |
| 2026-12-16 | Implementation notes: the group step is guarded; an unstored secret is revoked only when the write was refused | Code review findings |
| 2026-12-16 | V26 written as its own change (drops `service_principal_secrets`) | Rollout step 5 |
