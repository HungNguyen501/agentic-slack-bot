# RFC-002: Slack-native data access requests, reviewed by reply, provisioned by pull request, with synced form options

*Slack-native workflow for requesting, approving, and provisioning row-filter access to Databricks Unity Catalog data*

| | |
|---|---|
| Status | Implemented (section 4.5 and AC-27 to AC-33 were accepted by hungnguyen and implemented on 2026-12-13; they are not released yet; section 4.6 and AC-34 to AC-36 were requested by hungnguyen on 2026-12-15 and implemented, not yet reviewed by the data platform owner; section 4.7 and AC-37 to AC-39 were requested by hungnguyen on 2026-12-18 and implemented, not yet reviewed) |
| Authors | hung@100xteam.ai |
| Reviewers | n/a, implemented before the review process; reviewers are not recorded |
| Created | 2026-09-12 |
| Review deadline | n/a (implemented) |
| Serves | [PRD-002](../prd/PRD-002-data-access-request-form.md) FR-1 to FR-21 and NFR-1 to NFR-8, NFR-10, NFR-11 (NFR-9 and NFR-12 carry no target, see section 6). Proposed in section 4.5: PRD-002 FR-22 to FR-25, NFR-15, NFR-16. Section 4.6: PRD-002 FR-33, NFR-18 (NFR-10, NFR-15 amended). Section 4.7: PRD-002 FR-36, FR-37. Cancelling an approved request (FR-26 to FR-31) is [RFC-010](RFC-010-data-access-request-cancel.md) |
| Depends on | RFC-001 ([RFC-001-scheduled-reports.md](RFC-001-scheduled-reports.md)), only for scheduled dataset sync: it reuses the `schedules` table and the scheduler. The request, review and manual sync parts depend on nothing |
| Supersedes | none |
| Size | Large (26 acceptance criteria; see Implementation notes about splitting the synced-datasets part) |

## 1. Summary

Users asking for row-filter access to Databricks data used to go through a manual process outside Slack. This RFC describes the design that lets a user request it in a Slack thread through a form, lets a designated reviewer approve or reject it by reply, and turns an approval into a Databricks identity plus a governance pull request that a human merges. The form's dropdown data (locations, companies, tags) comes from reference data copied from Databricks into the bot's own database ("synced datasets"). The main trade-off is that the always-on receiver, which is otherwise only a signature check and an enqueue, takes two narrow exceptions (opening the form, validating it) because Slack's timing demands it, and a cached snapshot of the dropdown data makes a form at most one button-lifetime old.

## 2. Context

Status when this document was written: the feature is adopted and in production for one bot and one request category. Slack channel of the original discussion: `#data-access-requests`. The design is the current implementation: the request form, the split between the always-on webhook layer and the background worker that handles it, the records that back it, and the review and approval flow that turns an approved request into a pull request. The product need is in [PRD-002](../prd/PRD-002-data-access-request-form.md).

What the original document claimed as the business impact (kept as it was written; none of it is a measured figure, see PRD-002 section 9):

- Removes the manual, ticket-driven process for requesting row-level data access, cutting turnaround time from days to minutes.
- Keeps access grants auditable: every request and its resolution is a durable, timestamped record, and every approval produces a traceable pull request against the governance configuration.
- Reviewer authorization is scoped per request category (per Slack channel), so different data domains can have different reviewers without any code change, configured entirely as data.

Constraints:

- Slack gives a button click about three seconds to open a form (`views.open`) and requires field errors to come on the `view_submission` response itself.
- The receiver may not read Supabase or call Databricks (architecture.md "Service Boundaries").
- Slack rejects a whole modal if any select-menu limit is exceeded.
- The location, company and tag choices were lists in the code, so every change meant a deploy.

## 3. Goals and non-goals

### Goals

- Let any user request access to a defined category of data (today, row-filter access to a table) from within a Slack thread (FR-1, FR-4, FR-6, FR-7).
- Ensure only designated reviewers can approve or reject a request, and only for categories authorized in the channel where it was requested (FR-8 to FR-11, NFR-2).
- Provision the underlying Databricks identity (a service principal or a user) and the corresponding governance pull request automatically on approval, with no manual configuration editing (FR-12 to FR-14).
- Keep the always-on webhook layer free of business logic, with only two narrowly scoped, documented exceptions needed to satisfy Slack's own timing constraints (NFR-1).
- Keep the form's dropdown data current without a deploy, and never show a half-written or unusable list (FR-2, FR-3, FR-17 to FR-21).

Design requirements the original document stated (each is carried by the acceptance criteria in section 8):

- Must not require the requester to be an admin or otherwise whitelisted: any user in an authorized channel can start a request.
- Form field validation (email format, one email per line) must happen synchronously, so Slack can show inline form errors before the form closes.
- Channel-to-category authorization must be re-checked at later stages, since that mapping can change between steps. In the code the stages are the request, the submission and the approval; the button click does not check it (see Implementation notes).
- A submission requesting multiple people must produce one independent request per person, so each can be reviewed and approved on its own.
- Approval must be safe to retry: re-approving an already-approved request must never duplicate the resulting pull request or its contents.
- The reviewer identity check must use the reviewer list captured for that specific request category, not the bot's general admin list; these are deliberately separate concepts.
- Requests must expire (24 hours) and an unopened form button must expire independently (1 hour), and both must be enforced without relying on the user not clicking late.

### Non-goals

- Request types other than row-filter access, and plain-user requests from the form (the form offers only service principals; see Risks and open questions).
- Merging the pull request. The bot's approval only opens it.
- A background sweep that closes or announces requests past their 24-hour expiry.
- Revoking access.
- A synced-datasets feature for other consumers' products: the module is generic, but this RFC only specifies the two datasets the form reads.
- Moving the form's fixed lists (filter column, scope column, principal type, groups) into synced data.

## 4. Proposal

### 4.1 Overview

The request starts as an agent tool call and ends as a pull request. A tool checks eligibility and posts a button; the receiver opens the form straight from the click and validates the submission synchronously; the worker records one pending request per person; a reviewer's `approve` / `reject` reply is handled by plain code before the agent loop runs; approval resolves the identity in Databricks and opens one pull request per ticket on the governance repository. The form's dropdown options are built by the worker from synced datasets and snapshotted into Redis when the button is posted, so the receiver never touches the database.

#### High-Level Flow

```mermaid
sequenceDiagram
    participant User
    participant Slack
    participant Webhook as webhook layer
    participant Worker as background worker
    participant Database
    participant Databricks
    participant GitHub

    User->>Slack: asks the bot for access to something
    Slack->>Webhook: forwards the message
    Webhook->>Worker: hands off for processing
    Worker->>Database: checks whether this request type is allowed in this channel
    Worker->>Slack: posts a message with an "Open form" button

    User->>Slack: clicks "Open form"
    Slack->>Webhook: button click
    Note over Webhook: checks the button hasn't expired,<br/>then opens the form directly<br/>(must respond within seconds, can't queue)
    Webhook->>Slack: opens the form

    User->>Slack: fills form, submits
    Slack->>Webhook: form submission
    Note over Webhook: validates the fields synchronously<br/>so Slack can show inline errors
    Webhook->>Worker: hands off the validated submission
    Webhook->>Slack: closes the form

    Worker->>Database: re-checks channel authorization
    Worker->>Databricks: looks up the requested identities
    loop for each requested person
        Worker->>Database: records a new pending request
    end
    Worker->>Slack: posts a summary with approve/reject instructions

    User->>Slack: replies "approve" (or "reject") referencing the request
    Slack->>Webhook: forwards the reply
    Webhook->>Worker: hands off for processing
    Note over Worker: handled as plain, deterministic logic,<br/>not routed through the bot's reasoning
    Worker->>Database: looks up the request, checks reviewer/status/expiry
    Worker->>Databricks: provisions or verifies the identity
    Worker->>GitHub: opens (or reuses) the governance pull request
    Worker->>Database: marks the request approved, with the PR link
    Worker->>Slack: posts a confirmation with the PR link
```

### 4.2 Components and data flow

#### Entry Point 1: Requesting Access

- A user asks the bot for access in a Slack thread; the bot recognizes this as a data-access request (the `request_data_access` tool, category `data_access`, open to any user and gated by channel).
- The bot checks whether the requested category is authorized for the channel it was asked in. If not, it declines politely with no side effects.
- If authorized, it reads the synced form-option datasets, stores a snapshot of the resulting dropdown options in Redis (kept as long as the button lives), and posts a message with a button. The button carries just enough context (which category, which channel/thread, who asked, who the eligible reviewers are, an expiry, and the token of the options snapshot) to open the right form later. Nothing is recorded as a request yet.
- If a dataset the form needs has never been synced (or can't make a valid form), the bot declines without posting a button and says an admin must sync the data first.

#### Entry Point 2: Opening the Form

- Handled directly by the always-on webhook layer: one of two narrowly scoped exceptions to "the webhook layer contains no business logic," because Slack requires the form to open within a few seconds of the button click, a latency guarantee an asynchronous background queue can't reliably provide.
- The webhook layer checks the button's expiry, attributes the request to whoever actually clicked it (not necessarily who it was originally posted for), loads the options snapshot from Redis, and builds the form. It reads no database: the worker already did that when it posted the button. A button with no snapshot (posted before this change, or whose snapshot expired) is treated as expired, and an expired button enqueues `worker.tasks.notify_access_request_button_expired`, which tells the thread "This request button has expired. Please ask again to get a new one." The lookup has a one-second overall deadline, far inside Slack's three seconds; if Redis is slow or unreachable the click is acknowledged and logged, nothing is queued (the queue lives in the same Redis), and the user can simply click again.

#### Submission Validation

- Form submission is also handled synchronously by the webhook layer, the second documented exception, because Slack requires field-level errors to come back on the submission response itself, before the form closes; a delayed reply from the background worker would arrive after the form is already gone.
- Validation itself is simple and self-contained: it parses and deduplicates the submitted emails (case-insensitively), rejects comma-separated entries (one per line is required), and checks each against a standard email format. Any problems are returned as inline, per-field errors. Select fields are required by Slack's own input blocks; a submitted value is not checked against the synced data.
- On success, the webhook layer enqueues `worker.tasks.process_data_access_submission` (job timeout 120 s, no RQ retry) and closes the form.

#### Worker Processing

Once handed off, the background worker:

1. Re-checks channel authorization: the category may have changed since the button was first posted.
2. Performs one batched identity lookup in Databricks for all requested emails together (rather than one lookup per person), to stay well within its processing time budget.
3. Creates one independent request record per requested person, each carrying the shared form details plus its own resolved identity. For a service principal request whose principal does not exist yet, the record carries a placeholder and the principal is created on approval.
4. Posts a single Slack message (split into chunks if long) summarizing everything that was created, including approve/reject instructions addressed to that category's reviewers.

#### Review & Approval

Approval and rejection are handled as plain, deterministic logic, evaluated before the bot's normal reasoning even runs (in `reply_to_mention`, on the first word `approve` / `reject`), so that "approve" or "reject" is exact, testable, predictable behavior rather than something inferred by the bot:

- The request is looked up scoped to the specific thread it was submitted in: a reply in one thread can never act on a different thread's request.
- It's refused if the request is already resolved, past its 24-hour expiry, or if the person replying isn't on that request's reviewer list (the list the category had when the button was posted, carried to the request; distinct from the bot's general admin list). A reply naming no id, or more than one id, is answered with a prompt and changes nothing.
- On approval, channel authorization is re-validated one more time, then:
  - For a service-principal request: the identity is created if it doesn't already exist, and added to the requested groups (a group name that does not exist in the workspace is skipped with a warning).
  - For a user request: the person is re-verified to still exist; approval is refused if not.
  - The new governance rule (and, for service principals, a refreshed audit snapshot of all service principals) is generated.
  - A pull request is opened (branch `govern/<ticket id>`, sanitized for git), or reused and its title and body refreshed, if one is already open for the same underlying ticket, against the data platform's governance repository. The body covers every request already approved on that ticket (across bots and threads).
  - The request is marked approved, with the resulting PR link and resolved identity recorded.
  - The reply tells the reviewer that merging the PR applies the change (the repository's own CI/CD deploys it) and that the bot does not merge.
- On rejection, the request's status is simply updated.

The review reply is posted as a "working on it" placeholder that is then replaced by the result, because the approval does real I/O.

#### Where it lives in the repo

- **Layer placement.** The data access flow is legacy-layout code and stays so: `agent/access_control/` (tool, categories, requests, submission, review, principals, service principals), `agent/forms/` (pure modal view, option building, validation), `agent/pr/` (pure rule and PR text, plus the repository workflow on `connectors/github.py`). The dataset sync is in the layered layout: `dataset_sync/core` (`DatasetSyncService`, ports `DatasetReader`, `DatasetRepository`, `DatasetFetcher`, `FailureNotifier`, `DatasetSyncConfigs`, errors, models), `dataset_sync/infra` (`SupabaseDatasetRepository`, `DatabricksDatasetFetcher`, `SlackFailureNotifier`), `dataset_sync/presentation/tools.py`. The scheduled kind uses `schedules/` (`add_dataset_sync`, `get_dataset_sync_schedules`). `worker/wiring.py` builds `dataset_sync_service()` and hands it to the tools in `ToolServices`. `agent/access_control/tools.py` still builds a `SupabaseDatasetRepository` itself, with a comment saying so, until the feature is migrated.
- **Service boundaries.** Receiver: signature check, the two interactivity exceptions above (a Redis read and a pure function, no Supabase), and enqueue. Worker: everything else (eligibility, snapshot, submission, review, sync). Scheduler: evaluates the `dataset_sync` schedule rows and enqueues `worker.tasks.process_dataset_sync` (job timeout 300 s, no RQ retry: the next tick is the retry).
- **Stable contracts.** RQ job paths: `worker.tasks.reply_to_mention`, `notify_access_request_button_expired`, `process_data_access_submission`, `process_dataset_sync`. The Redis key `access_form_options:{token}` and the button `value` shape (`request_type`, `channel`, `thread_ts`, `requester_id`, `reviewers`, `options_token`, `created_at`, `expires_at`), which are a contract between worker and receiver. The modal `callback_id` `access_request_form` and the button `action_id` `open_access_request_form`. Migrations V2, V3, V4, V10, V11.
- **Agent surface.** `request_data_access` (category `data_access`; any user; channel-gated; not in `ToolPolicy.READ_ONLY_TOOLS`, so it is not offered after a channel or file was read in a run). `list_synced_datasets` (read-only, in `READ_ONLY_TOOLS`), `sync_dataset` and `schedule_dataset_sync` (category `dataset_sync`, bot admins only, not scoped to the calling bot). Agent skills `11_data_access_requests.md` and `14_dataset_sync.md`.
- **Configs and env vars.** `AccessControlConfigs` (form limits, repo paths, PR template, patterns, wording), `DatasetSyncConfigs` (row cap, minimum interval, shrink guard), `ReceiverConfigs` (the 1 s lookup deadline), `AgentConfigs.ACCESS_REQUEST_BUTTON_TTL_SECONDS`. Env: `GIT_REPO_PAT_DATA_PLATFORM` (or the GitHub App variables), `DATABRICKS_HOST`, `DATABRICKS_WAREHOUSE_ID`, `DATABRICKS_ACCESS_TOKEN`; no variable was added by this feature.

#### External Systems Touched

- **Slack**: posting messages, opening the form, and updating/removing messages as the flow progresses.
- **Databricks SQL warehouse**: the dataset sync's read-only queries (locations and row-filter tags).
- **Databricks identity directory**: batched lookup of users/service principals by email, service-principal creation, and group membership updates.
- **GitHub**: idempotent branch and pull-request creation against the data platform's governance repository, appending the new rule and regenerating the audit snapshot.

### 4.3 Interfaces and data model

#### Form Fields

| Field | Type | Notes |
| --- | --- | --- |
| Ticket ID | free text | Used in the resulting PR title and the branch name |
| User email(s) | free text (multiline) | One per line, no commas |
| Filter column | dropdown | Fixed: location, location market |
| Allowed value | dropdown | "ALL", a location (grouped by company) or a market code. **Synced data** |
| Scope column | dropdown | Fixed: company key |
| Scope value | dropdown | One of the company keys. **Synced data** |
| Principal type | dropdown | Currently only "Service principals" (the stored value; the user path exists in the submission and approval code but is not offered) |
| Groups | multi-select | Fixed: `gpt-schwazze-users`, `gpt-users`; `gpt-users` is pre-selected |
| Tags | multi-select | Governance tags. **Synced data** |

Fields marked **synced data** are not hard-coded: their options come from datasets copied from Databricks into the bot's database (see [Form Option Data](#form-option-data-synced-datasets)). Changing a location or tag needs no code change or deploy.

#### Form Option Data (synced datasets)

The location, company and tag dropdowns used to be lists in the code, so every change meant a deploy. They now come from **synced datasets**: reference data copied from Databricks into Supabase on a schedule or on demand. We keep it in our own database so the bot never queries Databricks while someone is opening a form.

The sync is a generic module, not form-specific; any feature that needs slowly-changing reference data can register a dataset and read it.

| Dataset | Source query | Feeds |
| --- | --- | --- |
| `store_locations` | `company_key, company, location_market, location, id as location_id` from `vireox.ai_semantic.unified_dim_store_locations` | Allowed value (locations grouped by `company`, plus the distinct `location_market` codes) and scope value (distinct `company_key`) |
| `row_filter_tags` | the distinct 4th entry of `target_columns` in `system.information_schema.row_filters`, as `tag_name` | Tags |

##### How a sync works

- **Full replace.** A sync re-runs the dataset's query and replaces the stored copy as a whole in one statement; there is no diffing or merging, so readers never see a half-written dataset.
- **Registry in Supabase.** The `synced_datasets` table holds one row per dataset: its name, description, the SQL, an enabled flag, the latest rows, and the outcome of the last attempt (`last_synced_at`, `last_status`, `last_error`, `row_count`). Adding a dataset is an INSERT, with no deploy. The SQL runs with the bot's Databricks token through a read-only guard (SELECT/WITH only, 50 s timeout), so write access to this table should be limited to the people who may already query Databricks through the bot.
- **One sync at a time.** The whole sequence (read the dataset's entry, run the query, check the result, replace the copy) runs under a per-dataset database lock. A manual and a scheduled sync can't overwrite each other, and the shrink check never compares against a stale row count. A second sync is refused rather than queued (a scheduled tick that finds one running does nothing).
- **Safe on failure.** A failed or timed-out query, or an empty result, never replaces the stored copy; the previous data stays in use and the error is recorded on the dataset. A result that would shrink a dataset of 10 or more rows below half its size is also refused unless an admin forces it (a query that suddenly sees few rows usually means lost privileges, not removed data). An empty result can never be forced.
- **Scheduled.** A recurring sync is a row in the existing `schedules` table with `kind = 'dataset_sync'` and `config = {"dataset": ...}`, picked up by the scheduler like any other schedule and run by the worker as `process_dataset_sync`. At most one active recurring sync exists per dataset (across bots; a bot can only remove its own, so changing another bot's has to be done through that bot), and the minimum interval is 60 minutes. Successful runs are silent; a failed run is posted in the schedule's channel.
- **On demand.** Admins (the bot's `admin_users`) can ask the agent to list datasets and their sync state, sync one now, or schedule a recurring sync. The agent is instructed to ask which dataset (showing the list) and what cadence and failure channel when the request is unclear, and to relay a refusal rather than retry it.

##### Runbook: syncing the form's two datasets

Both datasets are registered by migration V11 and start empty ("never synced"); the form refuses to open until both have synced once. The exact queries registered are:

```sql
-- store_locations
select company_key, company, location_market, location, id as location_id
from vireox.ai_semantic.unified_dim_store_locations

-- row_filter_tags
select explode(collect_set(regexp_replace(try_element_at(split(target_columns, ','), 4), "[ '\" ]", ""))) as tag_name
from system.information_schema.row_filters a
```

The form reads the columns `company_key`, `company`, `location_market` and `location` from the first and `tag_name` from the second, so a changed query must keep those names.

**Before the first run**

1. Apply the migrations (`make db-migrate`; `make db-migrate-info` should show V10 and V11 as `Success`).
2. Run the services on the new image (`make compose-up` locally rebuilds; elsewhere roll out the new image tag).
3. Your Slack user ID is in the bot's `admin_users` (`select id, admin_users from bots;`). Skip this if you use the command-line route below.
4. The Databricks token (`DATABRICKS_ACCESS_TOKEN`) can read the locations table and see every row filter. Unity Catalog only shows `information_schema.row_filters` entries the querying identity has privileges on, so a token without access gives a short or empty tags list.

**Run the sync, from Slack** (as an admin, in any channel the bot is in)

1. `@bot what datasets can be synced?` lists both datasets with their state.
2. `@bot sync store_locations`, then `@bot sync row_filter_tags`. Each reply gives the new row count.
3. To keep them fresh, schedule each one, for example:
   - `@bot schedule a daily sync of store_locations at 02:00 UTC, report failures in this channel`
   - `@bot schedule a daily sync of row_filter_tags at 02:15 UTC`

   Cron is UTC, the minimum interval is 60 minutes, the scheduler picks a run up within about 3 minutes of its time (`SCHEDULER_INTERVAL`, default 180 s), and successful runs post nothing. To stop one, say `@bot remove schedule <id>`; `@bot list schedules` shows the ids.

**Run the sync, from the command line** (no Slack or admin rights needed; same lock and safeguards)

```bash
docker compose exec worker python -c "from worker.wiring import dataset_sync_service; print(dataset_sync_service().sync_dataset('store_locations'))"
docker compose exec worker python -c "from worker.wiring import dataset_sync_service; print(dataset_sync_service().sync_dataset('row_filter_tags'))"
```

A `SyncResult(dataset=..., row_count=..., previous_row_count=...)` line means it worked; a failure prints the reason as a `DatasetSyncError`. Add `force=True` to `sync_dataset(...)` only to override the "much smaller than the stored copy" refusal.

**Check the result**

```sql
select dataset, row_count, last_status, last_error, last_synced_at from synced_datasets;
```

Expect `last_status = 'ok'`, a non-zero `row_count` for both, and a recent `last_synced_at`. Then ask the bot for data access in an allowed channel and click "Open Form": the allowed value, scope value and tags dropdowns show the synced data. Compare the counts and values with the lists that used to be in the code.

**If it fails**

| What you see | Meaning and fix |
| --- | --- |
| The form says a dataset "has not been synced yet" | Run the sync for that dataset. |
| `Databricks query failed: ... PERMISSION_DENIED` or `TABLE_OR_VIEW_NOT_FOUND` | The token can't read the table. Grant access, or check the table name. |
| `The query returned no rows` | For tags, the token probably can't see any row filters (see step 4). The previous copy is kept; an empty result can never be forced. |
| `returned N rows but the stored copy has M` | The result is under half the stored size, which usually means lost privileges. Fix that first; sync with `force` only if the drop is real. |
| `Query was cancelled (exceeded 50s timeout)` | Usually a cold warehouse; run it again. |
| `already running` | Another sync of the same dataset holds the lock; wait a minute. |
| `duplicate column name(s)` | Give each selected column a unique alias in the query. |
| The form says a dataset "is missing column(s)", or a value is "too long", or a dropdown has too many options | The data can't make a valid form under Slack's limits (see below); fix the source data or the query. |

**Changing a query or adding a dataset** needs no deploy:

```sql
update synced_datasets set source_sql = $sql$ select ... $sql$ where dataset = 'store_locations';

insert into synced_datasets (dataset, description, source_sql)
values ('my_dataset', 'What it is for', $sql$ select ... $sql$);
```

Then sync it. A query must be a `SELECT` or `WITH` and return at most 50,000 rows. The change applies to the next sync; the stored copy is not touched until then.

##### Why a Redis snapshot instead of reading Supabase at click time

Slack gives the receiver about three seconds from a button click to open the form, and the receiver is deliberately free of database access. So the worker, which is allowed to read Supabase, builds the dropdown options when it posts the button and stores them in Redis for the button's lifetime; the receiver only does a Redis read. The trade-off is that a form shows the data as of the moment the button was posted (at most an hour old).

##### Slack limits handled by the form builder

Slack rejects the whole modal if any limit is broken, so the data is checked when the worker builds the options, before anything is cached or a button is posted; a violation makes the bot decline with a message naming what to fix in the source data.

- A select menu allows 100 options (company keys and tags are checked); an option group allows 100 options and a modal 100 option groups. A company with more than 100 locations is split into numbered groups ("Name (1/2)"), and the group count is checked after splitting, with the fixed "Wildcard" and "Market codes" groups included. Groups are kept as an ordered list, so groups with equal labels can't overwrite each other.
- Option text is limited to 75 characters and is shortened for display. An option's value is limited to 150 characters and is never shortened, because it identifies the access requested; a longer value is refused.
- Company keys and market codes can't be blank throughout, or the dropdown would be empty.

##### Known caveat

`system.information_schema` only shows row filters the querying identity has privileges on. The tags dataset is therefore only complete if the bot's Databricks token can see every row filter; the shrink guard is a backstop for a sudden drop, not for a token that was never able to see them all.

#### Database Schema

```mermaid
erDiagram
    bots ||--o{ access_request_categories : "owns"
    bots ||--o{ access_requests : "owns"
    synced_datasets ||..o{ access_requests : "feeds the form's options — no stored link"
    access_request_categories }o..o{ access_requests : "matched at request time by bot + type — no stored link"

    access_request_categories {
        uuid id PK
        text bot_id FK
        text request_type "unique per bot"
        text_array channel_ids
        text_array reviewers
        timestamp created_at
        timestamp updated_at
    }

    synced_datasets {
        text dataset PK
        text description
        text source_sql
        bool enabled
        text_array column_names
        jsonb synced_rows
        int row_count
        timestamp last_synced_at
        text last_status "ok, error"
        text last_error
        timestamp created_at
        timestamp updated_at
    }

    access_requests {
        uuid id PK
        text bot_id FK
        text request_type
        text channel
        text thread_ts
        text requester_id
        text_array reviewers "snapshot taken when the button was posted"
        enum status "pending, approved, rejected"
        text ticket_id
        text user_email
        text principal_type
        text display_name
        text principal
        text filter_column
        text allowed_value
        text scope_column
        text scope_value
        text_array groups
        text_array tags
        text service_principal_id
        text pr_url
        timestamp expires_at
        timestamp created_at
        timestamp updated_at
    }
```

**Request categories**: maps a bot and request type to the Slack channels it may be requested from and the reviewers who may approve it:

| Field | Description |
| --- | --- |
| id | Unique identifier |
| bot_id | Owning bot |
| request_type | e.g. row-filter access; unique per bot |
| channel_ids | Slack channels authorized to request this category |
| reviewers | Slack users allowed to approve/reject |
| created_at / updated_at | Standard record timestamps |

**Access requests**: one row per requested person, the durable record of the request's full lifecycle:

| Field | Description |
| --- | --- |
| id | Unique identifier |
| bot_id | Owning bot |
| request_type | Matches a request category |
| channel / thread_ts | Where the request originated and is being discussed |
| requester_id | Who clicked the button |
| reviewers | Snapshot of the category's reviewers when the button was posted |
| status | pending / approved / rejected |
| ticket_id | Free-text ticket reference |
| user_email | The requested person's email |
| principal_type | Service principal (only option today) |
| display_name / principal | Resolved identity details, filled in on approval |
| filter_column / allowed_value | Row-filter definition |
| scope_column / scope_value | Scope (e.g. business unit) the filter applies within |
| groups / tags | Requested group memberships and governance tags |
| service_principal_id | Set on approval |
| pr_url | Set on approval |
| expires_at | 24 hours after creation |
| created_at / updated_at | Standard record timestamps |

**Synced datasets**: reference data copied from Databricks (see [Form Option Data](#form-option-data-synced-datasets)); workspace-wide, not per bot. Recurring syncs are rows of the `schedules` table (`kind = 'dataset_sync'`), not a column here.

| Field | Description |
| --- | --- |
| dataset | Name, the primary key (e.g. `store_locations`) |
| description | What it is and what uses it |
| source_sql | The read-only Databricks query that produces it |
| enabled | A disabled dataset can't be synced |
| column_names / synced_rows | Columns and rows of the last successful sync (values are strings) |
| row_count | Rows in the last successful sync |
| last_synced_at / last_status / last_error | Outcome of the latest attempt; a failure keeps the previous rows and `last_synced_at` |

There is no stored link from a request to its category: they are matched by bot and request type and re-read at the request, at the submission and at the approval, so a change to a category's channels (for example revoking a channel) takes effect on requests already in flight at their next step. The category's reviewers are different: they are captured into the button when it is posted and copied onto the request, and the review step checks the request's own copy, so a reviewer removed from the category afterwards can still decide requests already in flight (see Implementation notes).

### 4.4 Failure behaviour

What happens when a step or a dependency fails, as the code does it today. "Silent" means the user gets no message.

| Failure | What happens | What the user sees | Recovery |
|---|---|---|---|
| Category lookup fails at the request (Supabase down) | The tool returns an error string that includes the exception text | The bot relays an error; no button | Ask again |
| Request made in a channel without the category | Nothing stored | Polite refusal | Ask in an enabled channel |
| Dataset never synced, or data cannot make a valid form | Nothing cached, no button | The bot says what to fix and that an admin must sync | An admin syncs or fixes the data |
| Redis write fails when stashing options, or Slack fails when posting the button | Error returned from the tool; a snapshot already written stays until its 1 h TTL | An error message; no button | Ask again |
| Redis slow (over 1 s) or down at a click | Click acknowledged and logged; nothing queued | No form | Click again after recovery |
| Click on an expired button, or one with no readable snapshot | An expiry notice job is enqueued | "This request button has expired" in the thread | Ask again for a new button |
| `views.open` fails at a click | Not handled in the handler: the exception propagates as an HTTP error | Slack's own error on the click | Click again |
| Invalid emails on submit | Slack gets `response_action: errors` and the modal stays open | Per-field error | Fix and resubmit |
| Redis down when a valid submission is enqueued | The exception propagates as an HTTP error; nothing recorded | Slack reports an error on the form (Slack's behaviour, not tested here) | Resubmit |
| Worker fails while processing a submission (category lookup, Databricks lookup, Supabase insert, Slack post) or runs past 120 s | The job fails and is not retried (no `retry` on this enqueue). Requests inserted before the failure remain pending, and the summary may never be posted | Silent: the form is already closed | Resubmit; this can leave orphan pending requests that expire (see Risks) |
| Category revoked between request and submission | No rows are written | "no longer available" message | Contact the data team |
| Review reply: wrong user, already decided, expired, other thread's id, no id, many ids | Nothing changes | A message naming the reason | As the message says |
| Approval fails after the principal was created (Databricks, GitHub, Supabase failure) | Exception is caught in `reply_to_mention`; the request stays pending; the created principal remains | "Sorry, something went wrong while processing that review decision." | The reviewer approves again: the principal is found, the branch and pull request are reused, the rule is not appended twice |
| Approval succeeds but the confirmation post fails | The request is already approved; the job fails and RQ retries it (up to 3 times, from the mention enqueue) | A retry answers "already approved and can't be changed", without the PR link | Read the link from the request or GitHub |
| Two reviewers decide at once | No compare-and-set on the status; the pull request work is idempotent, a reject racing an approve can leave either status | Both may get a success message | See Risks |
| Sync query fails, times out (50 s), is empty, too large (over 50,000 rows), or shrinks sharply | The stored copy is kept; the error is recorded on the dataset | An admin sees the reason in the reply (manual) or in the failure channel (scheduled) | Fix the query or privileges; force only a real shrink |
| Supabase fails while saving a scheduled sync | Reported in the schedule's channel, then re-raised so the job shows as failed | The failure post | The next tick retries |
| Another sync of the dataset is running | The second is refused (manual) or silent (scheduled) | "already running; try again in a minute" | Wait |

### 4.5 Stricter form checks and reviewer notes (added 2026-12-13, see Implementation notes 11 to 14)

Serves PRD-002 FR-22 to FR-25, NFR-15, NFR-16. Cause: a request on 2026-12-10 carried the email `Jacob.Ray@vireohealth.com)`. `EMAIL_PATTERN` (`^[^@\s]+@[^@\s]+\.[^@\s]+$`) accepts a `)` in the last label, so the form let it through, the bot created the service principal `svc-Jacob.Ray@vireohealth.com)` and opened a pull request with the same text. The ticket id is free text, and `_branch_name` turns each space into a dash, so `CENG - 1689` becomes `govern/CENG---1689` and differs from the branch of `CENG-1689` (a second pull request for one ticket, against FR-14).

**Layer placement.** Pure rules in `domain/access_control/`: the email pattern stays in `AccessControlConfigs` (a stricter `EMAIL_PATTERN`, plus an error wording for it); `emails.py::parse_emails` lower-cases; a new `ticket_ids.py` holds `normalise_ticket_id(raw) -> str | None` with its pattern in `AccessControlConfigs`. `api/access_request_view.py::validate_submission` (the receiver's synchronous check) calls them and adds an error on the `ticket_id` block. The worker (`service/access_control/submission.py`) calls the same two functions on the raw fields again, so the job payload does not change and the receiver and worker cannot disagree. The reviewer notes are built in `submission.py` (a function per note) on top of calls that already exist.

**Stable contracts.** None changes: the job path `worker.tasks.process_data_access_submission`, its arguments, the button `value`, the options snapshot and the modal `callback_id` stay as they are. The receiver still does no I/O: both checks are pure. No migration. Rollout is the image only (receiver and worker may roll in either order: a new receiver with an old worker still sends raw fields, and an old worker then stores them as typed, which is today's behaviour).

**Checks (FR-22, FR-23, FR-24).**

| Field | Rule | Result |
|---|---|---|
| Email | `^[A-Za-z0-9._+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}$` after trimming; no comma (as today) | Error `Invalid email address(es): <values>` on `user_emails`; accepted values are lower-cased before de-duplication |
| Ticket id | `^\s*([A-Za-z][A-Za-z0-9]{1,9})\s*-\s*(\d+)\s*$`; result `KEY-NUMBER` upper-cased | Error on `ticket_id`: "Enter a Linear ticket id such as CENG-1689"; the normalised value is stored and used for the branch, the title and the summary. An empty value is an error (today an empty ticket becomes the branch `govern/unspecified`) |

The team-key pattern is an assumption (PRD-002 section 13). A fixed list of keys would be one more `AccessControlConfigs` attribute and no other change.

**Reviewer notes (FR-25).** Each request's section in the summary gets a `Checks:` block of up to three lines, composed in `submission.py`:

1. Service principal: `exists` or `will be created on approval`. Already known: `principals.find_service_principals_by_emails` runs for the submission (it returns the record or nothing). No new call.
2. Access rule: `already has a rule (the pull request will say Existing)` or `new person`. One new GitHub read per submission: `data_platform_repo.base_rule_emails()` (the base branch's `rules_v2.yaml`), now returning lower-case emails, the same set `review.py` uses for the "New / Existing" label (so the note and the pull request cannot differ).
3. Groups: each requested group name missing from the workspace. One new SCIM Groups listing per submission (`service_principals._find_group_ids` already lists them at approval; a shared `list_group_names()` is added).

A call that raises or runs past its limit gives `could not check` for its line, is logged at warning level with no values, and never fails the submission. Each outside call carries its own HTTP timeout (a new optional `timeout` argument on `infra/clients/github.get_file` and on the SCIM listing; PRD-002 NFR-16 assumes 20 s). Notes are text only: nothing in `approve` / `reject` reads them. No language model is involved.

**Failure behaviour.**

| Failure | What happens | What the user sees |
|---|---|---|
| GitHub down or slow when the summary is built | The existing-rule line says `could not check`; the rest is unchanged | The summary, as today, with one line saying so |
| SCIM Groups listing fails | The groups line says `could not check` | Same |
| SCIM listing of service principals fails (as today) | The job fails and is not retried (section 4.4) | Silent, as today |

**Open for review.** Whether `Existing` should be decided against the base branch or the ticket's branch: 4.5 keeps the base branch, as `review.py` does, so the note and the pull request label agree.

### 4.6 Reviewer notes from a model guided by a skill (added 2026-12-15, see Implementation note 16)

Serves PRD-002 FR-33, NFR-18, D16. Cause: the notes of 4.5 say only whether the principal, the person's rule and the groups exist; a reviewer still has to compare the request with `rules_v2.yaml` and the locations by hand to see that, for example, `Clinton` is not a location of `agri_genesis_com`. Deterministic checks for that were written first and replaced on request (PRD-002 D16): each new convention would need a release. This section revisits alternative M of 4.5, rejected there; M's objections are answered below.

**Layer placement.** `domain/access_control/request_review.py` (pure): `review_instructions(skill_body)` (the text after the first `---` line of the skill, the part above it is for editors), `build_review_input(...)` (the JSON the model reads) and `parse_review(answer, emails)` (bounds the answer). `service/access_control/request_review.py::review_requests` reads the skill (`infra/db/agent_skills.get_by_name`, on every use), builds the input, calls the model and parses. `infra/clients/openai_access_review.py` is the model call (JSON mode, no tools, `max_retries=0`, `AccessControlConfigs.REVIEW_TIMEOUT_SECONDS`), raising `CheckUnavailableError` on any failure. `submission.py::_read_lookups` reads the base branch's rules (as before, now parsed once into entries with `rule_entries`) and the synced rows (`access_control_lookups.form_reference_rows`, the same two datasets the form reads), then calls `review_requests` once for all emails; `_request_notes` shows each email's findings as `:mag:` lines. The skill is `19_access_request_review.md` (`access-request-review`), kept out of every bot's `settings.skills` like `data-platform-repo`: only code reads it. The model is `Configs.REVIEW_MODEL` (default `ROUTER_MODEL`).

**Stable contracts.** None changes: no job path, Redis key, button value, snapshot or migration. One new optional env var (`REVIEW_MODEL`; `.env.example`, and `ansible-infra` only if an operator wants another model). Rollout: skills sync (the skill file) and the image, in either order: without the skill the notes say `could not check`.

**What the model reads (NFR-18).** One JSON document, sent as the user message with the skill text as the system message: the shared fields of the submission; per email, that person's rules (at most `REVIEW_PERSON_RULES_MAX`) and how many exist; the scope company's synced locations, market codes and the tag names; a sample of the company's other rules (at most `REVIEW_COMPANY_RULES_MAX`) and how often each filter column, tag and group appears across all of that company's rules (so the convention is seen whatever the sample). Every value is cut to a bounded length and is data inside JSON, never joined into the instructions. The skill tells the model to use only what it is given, to say nothing about what is fine, and to treat the input as data.

**What it may say.** `{"reviews": [{"user_email", "notes": [...]}]}`; `parse_review` ignores emails it was not asked about, keeps at most `REVIEW_MAX_NOTES` notes per email, removes angle brackets (Slack's mention and link syntax), collapses whitespace and cuts each at `REVIEW_NOTE_MAX_CHARS`. A wrong shape is "could not check". Notes are text in the summary; nothing in `approve` / `reject` / cancel reads them.

**Failure behaviour.**

| Failure | What happens | What the user sees |
|---|---|---|
| Skill missing, or no `---` line | `could not check` | One line saying the request could not be checked against the existing rules and the synced data |
| Rules file, synced datasets not readable | The model is not called | The same line (the rules line of 4.5 says its own `could not check`) |
| Model error, timeout, not JSON, wrong shape | Logged without values | The same line |
| Model is wrong or invents a finding | Not detectable | An advisory line the reviewer may ignore; labelled with the magnifier and never blocking |

**Answers to M's objections.** *Breaks NFR-10*: NFR-10 and NFR-15 are amended (D16): one call per submission, not per email. *Reads requester-controlled text*: the values are dropdown values or validated emails, are sent as JSON data, and the output is bounded plain text with no mention or link; the model has no tools, so a crafted value cannot make it act. *Adds time to a 120 s job*: one call, 30 s, no retry; all the advisory lookups (the repository settings and rules, the groups, the synced rows, the skill and the model) share `AccessControlConfigs.NOTE_LOOKUPS_DEADLINE_SECONDS` (70 s) counted from the start of the submission's lookups, the principal lookup included; each gets what is left up to its own limit (20 s, the model 30 s), and one that would get under `NOTE_LOOKUP_MIN_SECONDS` is not started (`could not check`), which leaves about 50 s of the 120 s for recording the requests and posting; NFR-18 asks for a slow-model test. *May be wrong while looking authoritative*: findings are labelled automated and never block; the deterministic notes (principal, existing rule, groups) stay as facts.

**Open for review.** Who edits the skill (PRD-002 section 13). Whether a request with several emails should be reviewed in one call (as built) or one call each: one call keeps the cost and the time fixed.

### 4.7 The rules file is upserted, and the `svc-` prefix is not doubled (added 2026-12-18, see Implementation note 17)

Serves PRD-002 FR-36, FR-37, D18. Cause: an approval appended a block, so a second form for the same person (more tags or groups) wrote a second rule with the same identity, and `svc-<email>` doubled the prefix of an email that already had it.

**Layer placement.** `domain/access_control/rule_edits.py` (pure): `upsert_rule(content, request)` (returns the text and whether a second rule had to be added), `rule_values(content, request)`, `withdraw_rule(content, request, kept)` and `has_unexplained_rule`; `domain/access_control/rules_yaml.py` (the one safe reader of a rules text: no aliases, bounded nesting, `CheckUnavailableError` otherwise); `VerifiedAccessRequest.rule_key()` (the identity: every field of `field_items()` but `groups` and `tags`, the email read ignoring case). `domain/access_control/emails.py::service_principal_name`. `service/access_control/data_platform_repo.py` (`open_data_access_pr` takes the request and upserts; `remove_rule` and `granted_by_others` serve the cancel) and `cancel.py`. No `api`, `infra` or wiring change.

**Stable contracts.** None changes: no job path, Redis key, button value, snapshot or migration. The file keeps its shape: a rule added by an approval is the same text as before; a rule extended by one has its `groups` / `tags` line rewritten as a flow list. Rollout: the image only.

**Upsert.** The file is parsed with YAML's node tree (positions only; the text is edited, not re-dumped, so the diff is the changed lines). Every rule whose identity equals the request's gets the request's groups and tags added: existing values keep their order and spelling (quotes, a trailing comment), new ones follow, a value is listed once, and a block list or an empty value becomes `[a, b]`. A missing `groups` / `tags` key is added after the rule's last line. Nothing is written when the rule already holds every value. A rule that is a flow mapping is not edited: the request is appended as a rule of its own, as before. A rule with the request's identity whose lists are not lists of texts refuses the approval (note 18 (n)). The edited text is parsed again and must hold the request's values, else the request is appended. Matching reads the *ticket's branch* file, which started as a copy of the base branch, so rules on `master` and rules added by an earlier request on the ticket are both found.

**Cancel (amends RFC-010).** The exact block is no longer there to remove. A cancel computes what stays: the groups and tags that the base branch's rule with the same identity and the other approved requests on the pull request with that identity grant. It takes off the request's values not in that set (`withdraw_rule`), deletes the rule when nothing stays and nothing else has the identity, and does nothing when the request's values are all granted (the plan says "leave its rule in place"). `has_unexplained_rule` now compares by identity and by values: a rule on the branch is explained when the base branch's file and the other requests' entries, together, hold every group, tag and other key it holds. A rule with a value no one granted (a hand edit) refuses the cancel as before.

**Service principal name.** `service_principal_name(email)` is `svc-<email>`, or the email when it already starts with `svc-`. The lookup also accepts the doubled name, so a principal made before this change is found, not duplicated.

**Alternatives.** (P) Union only values the base branch lacks, never edit text: rejected, a rule would still be duplicated. (Q) Re-dump the whole file with a YAML library: rejected, one approval would rewrite thousands of lines and lose comments and quoting. (R) Record per request what it added (new column) instead of recomputing: not chosen, it needs a migration and still cannot tell a later hand edit.

**Failure behaviour.** A rules file that is not YAML, or a rule that has to change and cannot be edited safely (its lists are not lists of texts, or it is a flow mapping that holds a value to take off), refuses a cancel with the existing "rule can't be taken off" reply and nothing changed (a flow mapping that holds nothing to take off is left alone); an approval on such a file fails before anything is written, as before.

## 5. Alternatives considered

The original document recorded design discussions, not a rejected-options table. The rows marked "recorded" come from the document's own rationale or the code's comments; the rows marked "not recorded at the time" are realistic options that nobody is recorded as having weighed, listed only so a reviewer sees what the choice was against.

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: receiver opens the form itself and validates in the click and submit handlers, with the dropdown data in a Redis snapshot | The design above | Meets Slack's 3 s window and inline-error rule; no Supabase read in the receiver | Two exceptions to the receiver's two-job rule; form data up to one button-lifetime old | Chosen (recorded): the queue cannot guarantee the latency, a late worker reply arrives after the form closes |
| B: send the click and the submission through the job queue like a mention | Receiver only enqueues | Keeps the receiver rule intact | The form cannot open reliably within about 3 s; field errors would arrive after the form closed | Rejected (recorded): same two reasons as A |
| C: receiver reads Supabase at click time instead of a Redis snapshot | Fresh data on every click | Always the latest data | Breaks "the receiver never touches Supabase"; database latency inside the 3 s window | Rejected (recorded in "Why a Redis snapshot") |
| D: keep the location, company and tag lists in code | The state before this change | No sync machinery | Every business change needs a deploy | Replaced (recorded: "used to be lists in the code") |
| E: query Databricks live when the form opens | No copy to keep fresh | No staleness | Warehouse latency (up to 50 s) in a 3 s window; a cold warehouse | Rejected (recorded in the intro of "Form Option Data": the bot must not query Databricks while someone opens a form) |
| F: exact-keyword approve/reject handled before the agent loop | The design above | Predictable, testable for a security decision | Reviewers must use the keyword | Chosen (code comment in the review module: exact-keyword detection chosen over inferred intent) |
| G: let the agent loop decide whether a message is an approval | The model reads intent | Natural phrasing | Not deterministic for a decision that changes access | Rejected (recorded in the same comment) |
| H: apply the change directly, or auto-merge the pull request | The bot finishes the job | Faster | No human check on the governance repository | Not recorded at the time; the code only opens the pull request and says so in its reply. Treat as an assumption that this was deliberate |
| I: one request for a whole submission instead of one per person | Simpler records | One id to approve | Cannot approve or reject people separately | Not recorded at the time; the document states the requirement for one request per person |
| J: do nothing (keep the manual process) | The previous state | No build | The problem in PRD-002 section 1 | Not chosen |
| K (4.5): validate emails with the `email-validator` package | Library rules, optionally DNS checks | Fewer hand-written rules | A new dependency in the receiver, which may import only pure code; deliverability checks do DNS I/O inside Slack's synchronous window; accepts forms (quoted names, international addresses) the data platform's tooling may not | Not chosen: a stricter pattern in `AccessControlConfigs` is enough and stays pure |
| L (4.5): check the ticket in Linear | An API call, in the worker, with a warning | Catches a ticket that does not exist | A new external system, key and env var (ansible-infra), and a Linear outage affecting submissions | Not chosen (PRD-002 D13): format only |
| M (4.5, revisited in 4.6): a language model writes a comment on each request | Free-text review of the request | Can notice odd combinations | A model call after the request (breaks NFR-10), reads requester-controlled text, adds time to a 120 s job, may be wrong while looking authoritative | Not chosen in 4.5 (deterministic notes first); chosen in 4.6 for the comparison with the existing rules, with the bounds above (PRD-002 D16) |
| N (4.6): the comparison as coded rules (`domain`) | A pure function per check: value not a location of the company, a rule that already covers it, the company's usual tags | No model, no cost, testable, exact | Each new convention is a code change and a release; the checks the data platform wants are not known up front (built first on 2026-12-15 and replaced at the requester's request) | Not chosen (PRD-002 D16) |
| O (4.6): the model reads GitHub and Databricks itself (tools) | An agent with query tools | Can find anything | Unbounded cost, time and reach for an advisory note | Not chosen: the facts are gathered by code and given to it |

## 6. Cross-cutting concerns

| Concern | Impact and handling |
|---|---|
| Security | Interactivity payloads are verified with the bot's Slack signing secret (HMAC-SHA256, 5-minute window) before any handling; the button `value` and the modal `private_metadata` come back in signed payloads. Who may do what: any user in an enabled channel may start a request; only a reviewer on the request may decide it; only bot admins may list, sync or schedule datasets. Channel eligibility is re-read at the request, the submission and the approval. The tool that posts the button is offered to the model like any tool, but a form still needs a human click and a reviewer's reply, and it is not offered after channel or file content was read in a run. GitHub credentials (App or PAT) and the Databricks token come from the environment, never from the database; the bot's approval only opens a pull request, so merging on GitHub is a second control. `source_sql` runs with the bot's Databricks token (SELECT/WITH only), so write access to `synced_datasets` is as sensitive as that token. Nothing forbids a requester who is also a reviewer from approving their own request (open question). A reviewer removed from a category can still decide requests already in flight. |
| Privacy and compliance | The requested people's emails, the access scope and the ticket id are in the Slack thread, in `access_requests` and in the pull request body (with the requester's Slack user id). The synced reference data holds company, location, market, store id and tag names, no personal data. The submission log line records the request type, the requester id and a recipient count, not the fields. No code ever deletes a request or a snapshot: retention is open (PRD-002 section 13). |
| Reliability | One request per person, check-then-create branch and pull request, rule appended only if absent, find-or-create principal: an approval can be repeated. Expiry is enforced at action time (no background job to fail). The submission worker job is not retried, which loses a submission on a failure after the form closed (section 4.4). The status update has no compare-and-set. No availability target is set (NFR-9). |
| Observability | INFO logs: submission (type, requester, recipient count), approval ("Access request ... approved by ...; PR: ..."), sync results (rows, previous rows), scheduled sync failures (also posted to Slack), receiver warnings for unreadable snapshots and errors for timed-out lookups. No metrics, counters or alerts exist for failed form opens or for staleness; the list tool and the `synced_datasets` row show the last sync. Nobody is paged. |
| Performance and capacity | Option lookup in the receiver: one Redis GET under a 1 s deadline. Submission: one SCIM listing per submission (not per email), job timeout 120 s. Sync: one warehouse query (50 s wait, then cancelled), at most 50,000 rows, stored as one JSON value, read whole whenever a button is posted. A dropdown is capped at 100 options, a group at 100, a modal at 100 groups. Request volume is unknown (NFR-9); no load test exists. |
| Cost | No language model call after the request is made (submission, review and sync are plain code). The request itself is one agent tool call; the cost per request is unknown. Databricks warehouse time for each sync (one query per dataset); GitHub API calls per approval. |
| Compatibility | The button `value` and the options snapshot are a contract between receiver and worker: they change in one rollout of both (section 7). Buttons from before the snapshot existed are treated as expired. Job paths and Redis keys are listed under 4.2 "Stable contracts". Existing schedules continue to work: the new `dataset_sync` kind only widens an existing check. A new request type needs a category row only, unless the form needs new fields. |

## 7. Migration and rollout

The feature is already in production for one bot and one request category. Future request types are added purely as configuration (a new category record) with no code deploy required, unless the form itself needs new fields. V3 seeds the first category for one bot, only if that bot is registered.

Moving the dropdown data out of the code needs this order:

1. Apply the migrations (they create `synced_datasets`, register the two datasets, and allow the new schedule kind). Do this before deploying the image. Verify with `make db-migrate-info` (V10 and V11 `Success`). Rollback: nothing to undo for the image; the tables are additive and the schedule kind check is only widened.
2. Deploy the image to the receiver and the worker together (one rollout). The button's `value` and the Redis snapshot are a contract between them: while an old receiver runs next to a new worker, a click on a new button fails to open the form (the old receiver doesn't pass the options), and a click on a button from before the deploy is treated as expired. Expect form clicks to fail for the length of the rollout. From this point the form also refuses to open until both datasets have been synced. Rollback: redeploy the previous image tag to receiver and worker together; buttons posted by the new image then fail to open until they are asked for again.
3. Ask the bot as an admin to sync `store_locations` and `row_filter_tags`, check the row counts, then schedule each one (for example daily). Rollback: `remove schedule <id>` for each recurring sync.

Step 3 is only done once the synced lists have been compared with the ones that were in the code before.

Point after which rollback is no longer simple: once a `dataset_sync` schedule row exists, an image that predates the kind would not recognise it (inferred from the current scheduler code, where an unknown kind falls into the scheduled-question branch and would run its label as a question), and the widened schedule check cannot be narrowed while such rows exist. Remove the recurring syncs before rolling the image back past this feature. A migration that has run is never edited.

Slack scopes: this feature adds none beyond those that post messages and open forms (not re-verified for this retrofit).

## 8. Acceptance criteria

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | Given a channel where the request type is enabled, when any user asks the bot for access, then the thread gets a message with an "Open Form" button and a note that it lasts 60 minutes, and no request record exists yet. | PRD-002 FR-1, NFR-2 |
| AC-2 | Given a channel where the request type is not enabled (or the type is unknown), when a user asks, then the bot declines, posts no button and stores nothing. | PRD-002 FR-1 |
| AC-3 | Given the locations or the tags dataset was never synced, when a user asks in an enabled channel, then the bot says the form cannot open and an admin must sync the data, and posts no button. | PRD-002 FR-2 |
| AC-4 | Given synced data with a choice over 150 characters, more than 100 company keys or tags, or more than 100 option groups, when a user asks, then the bot declines naming the problem and posts no button. | PRD-002 FR-3 |
| AC-5 | Given a valid button, when a user other than the one who asked clicks it, then the form opens with the data of the moment the button was posted (even if the data changed since), and the request later recorded names the clicker as requester. | PRD-002 FR-4, NFR-8 |
| AC-6 | Given a button posted more than 60 minutes ago, or without a readable options snapshot, when it is clicked, then no form opens and the thread gets "This request button has expired". | PRD-002 FR-5, NFR-3 |
| AC-7 | Given Redis answers slowly (over 1 s) or not at all, when a button is clicked, then the click is acknowledged, no form opens, no job is queued and no request exists; clicking again after recovery opens the form. | PRD-002 NFR-1, NFR-7 |
| AC-8 | Given an email line with a comma, a malformed address, or no address, when the form is submitted, then the form stays open with an error on the email field and nothing is queued or recorded. | PRD-002 FR-6 |
| AC-9 | Given a valid submission with N distinct emails (the same email twice, in any letter case, counted once), when it is processed, then N pending requests exist, each with an expiry 24 hours after creation, and the thread has one summary listing N ids with approve and reject instructions and a mention of each reviewer. | PRD-002 FR-7, FR-16 |
| AC-10 | Given the request type was disabled for the channel after the button was posted, when the form is submitted, then the thread gets a "no longer available" message and no request is recorded. | PRD-002 FR-8 |
| AC-11 | Given a pending request, when a listed reviewer replies `approve <id>` or `reject <id>` in its thread, then the request is decided; a reply with no id gets a prompt and a reply with two ids is asked to act on one, in both cases without a change. | PRD-002 FR-9 |
| AC-12 | Given a user who is not in the request's reviewer list, or a request already approved or rejected, or an id from another thread, when `approve` is sent, then the bot says why and nothing changes. | PRD-002 FR-10, NFR-2 |
| AC-13 | Given a pending request older than 24 hours, when a reviewer replies approve or reject, then the bot says it expired and nothing changes. | PRD-002 FR-10, NFR-3 |
| AC-14 | Given the request type was disabled for the request's channel after submission, when a reviewer approves, then the bot refuses and the request stays pending. | PRD-002 FR-11 |
| AC-15 | Given an approved service principal request, then the service principal for the email exists in Databricks (one only) and is a member of the requested groups. | PRD-002 FR-12 |
| AC-16 | Given an approved request, then a pull request is open on the governance repository with the rule, the request record holds its link, the reply links it and says merging applies the change, and the pull request is not merged by the bot. | PRD-002 FR-13, FR-16 |
| AC-17 | Given two requests approved under one ticket id, then one pull request is open and its description lists both; given an approval of the same request repeated after an interruption, then the rule appears once and there is still one pull request. | PRD-002 FR-14, NFR-6 |
| AC-18 | Given a pending request, when a listed reviewer rejects it, then its status is rejected and no service principal or pull request is created. | PRD-002 FR-15 |
| AC-19 | Given GitHub or Databricks fails during an approval, then the reviewer gets an error message, the request stays pending and approving again succeeds once the dependency is back. | PRD-002 NFR-7, FR-14 |
| AC-20 | Given a user who is not a bot admin, when they ask to list, sync or schedule datasets, then the bot refuses; given a bot admin, then the list shows each dataset's last sync time, row count, last outcome and recurring sync, and a sync reports its new row count. | PRD-002 FR-17, NFR-2 |
| AC-21 | Given the source query fails, is cancelled after 50 s, returns no rows or more than 50,000 rows, when a sync runs, then the form keeps offering the previous data and the dataset's status shows the reason. | PRD-002 FR-18, NFR-5, NFR-7 |
| AC-22 | Given a stored dataset of 10 or more rows and a result under half its size, when a sync runs without force, then it is refused and the old data stays; with force it is accepted; an empty result is refused even with force. | PRD-002 FR-19 |
| AC-23 | Given a sync of a dataset is running, when another is requested, then it is refused with a message to try again shortly; a scheduled tick during it does nothing. | PRD-002 FR-20 |
| AC-24 | Given a cron more frequent than every 60 minutes, then scheduling is refused with the minimum stated; given a dataset that already has a recurring sync, then the existing one is returned; given a failed scheduled run, then the failure channel gets a message naming the dataset and reason, and a successful run posts nothing; the job is cut off after 300 s. | PRD-002 FR-21, NFR-5 |
| AC-25 | Given a submission is processed, then the worker log shows the request type, requester and recipient count and contains neither the emails nor the access scope. | PRD-002 NFR-4 |
| AC-26 | Given a submission, a decision or a sync runs, then no language model call is made by that step. | PRD-002 NFR-10 |
| AC-27 (4.5) | Given `Jacob.Ray@vireohealth.com)`, `jane doe@example.com`, `jane@example` or `<jane@example.com>` on an email line, when the form is submitted, then it stays open with an error naming that value, and nothing is queued or recorded; `jane.doe+x@sub.example.co` is accepted. | PRD-002 FR-22 |
| AC-28 (4.5) | Given `Jane.Doe@Example.com` and `jane.doe@example.com` on two lines, then one request exists, and its record, the summary, the service principal name and the rule show `jane.doe@example.com`; the pull request's "New / Existing" label compares lower-case addresses. | PRD-002 FR-23 |
| AC-29 (4.5) | Given the ticket `CENG - 1689` or `ceng-1689`, then the request, the summary, the branch and the pull request show `CENG-1689`; given `1689`, `CENG`, `CENG-`, `CENG-12a` or an empty value, then the form stays open with an error on the ticket field. | PRD-002 FR-24 |
| AC-30 (4.5) | Given two requests approved under `CENG - 1689` and `CENG-1689`, then there is one branch and one open pull request listing both (as AC-17). | PRD-002 FR-24, FR-14 |
| AC-31 (4.5) | Given a request for a group name that is not in the workspace, a person who already has a rule, and an email whose service principal exists, then the summary's section for each says so, and `approve` and `reject` behave as in AC-11 to AC-18. | PRD-002 FR-25 |
| AC-32 (4.5) | Given GitHub or the SCIM Groups listing fails or is slow when the summary is built, then the summary is still posted, with `could not check` on the affected line. | PRD-002 FR-25, NFR-16 |
| AC-33 (4.5) | Given a submission with the new checks, then no language model call is made for these checks (4.6 adds the one call of AC-36), the job finishes within 120 s with the checks slowed to their limit, and the log lines contain no email. | PRD-002 NFR-15, NFR-16 |
| AC-34 (4.6) | Given a request whose allowed value is not a location of its company in the synced data, and a model that answers with a finding, then the request's section shows that finding as a `:mag:` line, and a request with no finding shows that the automated review found nothing unusual. | PRD-002 FR-33 |
| AC-35 (4.6) | Given the `access-request-review` skill is edited and synced, then the next submission's review sends the new text to the model, with no deploy; given the skill is missing, the model is not called and the section says it could not check. | PRD-002 FR-33, D16 |
| AC-36 (4.6) | Given the model fails, times out or answers in a wrong shape, or the rules or synced data could not be read, then the summary is still posted with `could not check`, and `approve` and `reject` work as before; given a finding with `<!channel>` or a link in angle brackets, then the posted text has no angle brackets; given 10 emails, then one model call is made and the log lines contain no email. | PRD-002 FR-33, NFR-18 |
| AC-37 (4.7) | Given the branch's rules file has a rule for Jane with tags `[a]` and an approval for the same identity with tags `[b, a]`, then the file has one rule for her with `[a, b]`, no second rule, and approving the same request again writes nothing; given an approval whose identity matches no rule, then a rule is appended. | PRD-002 FR-37 |
| AC-38 (4.7) | Given a request that extended a rule on the base branch and one that appended a new rule, then cancelling each takes off only its own values (the first leaves the base branch's tags, the second deletes the rule); given another request on the ticket also asked for a tag, then the tag stays; given someone added a tag to the rule by hand, then the cancel refuses and nothing is changed. | PRD-002 FR-37, G6 |
| AC-39 (4.7) | Given an email `svc-etl@example.com`, then the summary, the created principal and the rule's `display_name` are `svc-etl@example.com`; given `jane@example.com`, then `svc-jane@example.com`; given a principal `svc-svc-etl@example.com` made before, then it is found and no second one is created. | PRD-002 FR-36 |

Release checklist (needs a person or another machine):

- [ ] Measure click-to-form time in staging under load (NFR-1 is bounded by a 1 s lookup, the total is not measured). Owner: not recorded.
- [ ] Compare the first synced lists with the lists that were in the code (the original step 3). Owner: not recorded.

## 9. Risks and open questions

| Item | Type | Owner | Needed by |
|---|---|---|---|
| A requester who is also a reviewer can approve their own request | open | not recorded (data platform owner) | not set |
| Reviewer removal does not affect requests already in flight (the original text said it does) | open | not recorded | not set |
| A failed submission job is silent and may leave pending requests the users never saw an id for | risk | not recorded | not set |
| Two reviewers deciding at once is unguarded | risk | not recorded | not set |
| No automatic sweep: a pending request past its 24 hours stays pending until someone tries to act on it | risk (by design) | not recorded | not set |
| Only the service-principal path is exposed today; the user-identity path exists and is exercised during approval-time re-verification, but no live category lets a request originate as a plain user | open | not recorded | not set |
| Reviewer authorization is deliberately per category, separate from the bot's general admin list used for schedule management: worth confirming this separation stays intentional as more request categories are added | open | not recorded | not set |
| The form's fixed lists (filter column, scope column, principal type, groups) are still in the code; only the data that changes with the business (locations, companies, tags) is synced. Groups could move to a synced dataset the same way if they start changing | open | not recorded | not set |
| A submitted value is not re-checked against the synced data: Slack only lets the user pick from the dropdown it was shown, so a value can be at most one button-lifetime (an hour) out of date | risk (accepted) | not recorded | n/a |
| The tags data is complete only if the bot's Databricks token can see every row filter (see the known caveat) | risk | not recorded | not set |
| Retention of requests and the audit trail; availability and volume targets | open | not recorded | not set |
| `views.open` is called synchronously inside the async receiver handler; a slow Slack call blocks the event loop for its duration | risk | not recorded | not set |

## 10. Decision

- Outcome: Accepted (recorded retroactively; the feature was already adopted)
- Date: 2026-09-12 (the date in the original header)
- Approved by: not recorded (this RFC was written after the feature shipped; see Revision log)
- Deciders: not recorded; the original header names only the author, hung@100xteam.ai
- Rationale: the receiver exceptions and the Redis snapshot are the only way to meet Slack's timing without breaking the receiver's no-database rule; plain-code approval keeps a security decision exact; synced datasets replace lists in code without querying Databricks at click time (section 5).
- Dissent: none recorded
- PRD requirements updated: none by this decision. PRD-002 was written afterwards and records the requirements the implementation already met.

## 11. Implementation notes

Corrections made while retrofitting this document to the PRD-first workflow (2026-12-07). Each is a place where the original text disagreed with the code; the text above now matches the code.

1. **Reviewer snapshot time.** The original said the request's reviewers are a "snapshot taken at submission time". In the code the category's reviewers are read when the button is posted (`dispatch_data_access_tool`), carried in the button `value` and the modal `private_metadata`, and stored on the request unchanged at submission (`submit_data_access_request` takes them from the job arguments). Fixed in the review text, the ER diagram and the field table.
2. **"A category change (revoking a channel or a reviewer) takes effect immediately on requests already in flight."** True for channels only: the submission and the approval re-read the category and check `channel_ids`. Reviewers are not re-read: the approval checks `user_id in row.reviewers`, the copy on the request. A reviewer revoked after the button was posted can still decide that request. Fixed in the text; listed under Risks and open questions. (architecture.md "Data Access Requests" step 3 says approval re-validates "reviewer membership (`user_id in row.reviewers`)", which is consistent with the code but not with the original RFC; that file is not edited here.)
3. **"Re-checked at every stage (button click, submission, approval)."** The button click does not check the category: the receiver reads only the Redis snapshot. The stages that check are the request (the tool), the submission and the approval. Fixed in the design requirements.
4. **Principal type value.** The form offers "Service principals" (plural), which is the stored value; the original said "Service principal".
5. **Groups field.** The original said only "Fixed". The code offers `gpt-schwazze-users` and `gpt-users`, with `gpt-users` pre-selected, and the label mentions Rocky Mountain GPT users. A group name that does not exist in the workspace is skipped with a log warning at approval, not an error.
6. **Expired-button notice.** The original did not mention the `notify_access_request_button_expired` job the receiver enqueues for an expired or snapshot-less button. Added to Entry Point 2.
7. **Failure behaviour was missing.** Section 4.4 is new. It records, from the code, that the submission job has no retry and a 120 s limit and fails silently, that requests are inserted one by one before the summary is posted, that `views.open` and the submission enqueue are not guarded in the receiver, and that the status update has no compare-and-set.
8. **Re-approval wording.** The original said re-approving "an already-approved request must never duplicate" the pull request. In practice a repeated approval of an approved request is refused ("already approved"). The duplicate-safety matters for a retry after a partial failure and for a lost confirmation, which the check-then-create branch, the pull request lookup and the rule-presence check cover. Stated that way in 4.4.
9. **Pull request scope.** The pull request body covers every request already approved on the ticket across bots and threads (the lookup is by ticket id only). Added to Review & Approval.
10. **Mention retries.** The review reply runs inside the mention job, which is enqueued with up to 3 retries; the original did not say so. Relevant to the lost-confirmation row in 4.4.

Observed but not changed here: the agent skill `11_data_access_requests.md` says emails may be "comma/newline separated", while the form rejects commas (one per line). The skill is not part of this change. (Fixed on 2026-12-13 with the cancel note, see note 14.)

Section 4.5 (2026-12-13), where the code differs from the text of 4.5:

11. **A separate form pattern.** 4.5 says "a stricter `EMAIL_PATTERN`". `EMAIL_PATTERN` is also what `generate_service_principal_secret` validates against (`api/service_principal_secrets.py`), and tightening it would change that tool. The form uses a new `AccessControlConfigs.FORM_EMAIL_PATTERN`; `EMAIL_PATTERN` is unchanged.
12. **An adapter for the notes' lookups.** `service` may not import `httpx`, so catching a GitHub or Databricks failure there is not possible. `infra/clients/access_control_lookups.py` reads the base branch's rules file and the workspace groups and raises `CheckUnavailableError` (new, in `domain/access_control/errors.py`); `submission.py` turns that into `could not check`. The parsing of `user_email` lines moved to `domain/access_control/access_control_rules.py::rule_emails` (pure, lower-case) and `data_platform_repo.base_rule_emails` now uses it, so the note and the pull request's New / Existing label cannot disagree. `review.py` compares lower-case emails, since rows submitted before this change may hold capitals.
13. **Timeouts.** `github.get_file` and `list_scim_resources` take an optional `timeout` (default 30 s, as before). It bounds each HTTP request. The groups listing also has an overall budget (`total_timeout`, the same 20 s): a listing still paging when it runs out raises `httpx.ReadTimeout`, which becomes `could not check`, so slow pages cannot add up past the submission job's limit. Both advisory lookups also run under a hard overall deadline (`access_control_lookups._within`, a thread and `future.result(timeout)`), because an httpx timeout bounds one wait and a GitHub App token request, its installation lookup and the file read each have their own. The groups listing is skipped when no group was requested. `rule_emails` ignores the quotes around a YAML value (`user_email: "a@b.com"`).
14. **Smaller points.** An empty ticket id is now refused by the form (4.5 said so); the worker still accepts a ticket as typed when it is not a Linear id (an old receiver during a rollout). The summary shows the notes as bullet lines under each request. The agent skill `11_data_access_requests.md` no longer says emails may be comma separated.
15. **Repository settings moved to a skill.** The data-platform repository name, its base branch and the paths of `rules_v2.yaml` and `service_principals.yaml` (`GithubConfigs.REPO`, `GithubConfigs.BASE_BRANCH`, `AccessControlConfigs.RULES_PATH`, `SERVICE_PRINCIPALS_PATH`) are the `config` block of the agent skill `data-platform-repo` (`src/resources/skills/18_data_platform_repo.md`), so a change is a skills sync (CI, on merge) and not a deploy. Code, not the model, reads it: `data_platform_repo.repo_settings()` selects the row from `agent_skills` and `domain/access_control/repo_settings.py::parse_repo_settings` returns a `DataPlatformRepo`; each approval, cancel and notes read loads it once and passes it to every `infra/clients/github.py` call (those functions now take it as their first argument). The skill is `always: false` and in no bot's `settings.skills`, so the model never sees it. Values go into GitHub URLs, so the parser accepts only a plain repository name, a branch and repository-relative paths (no `..`, no leading `/`), and refuses unknown keys, so a typo is an error. There is no fallback to built-in values, as with the other skills: a missing or unusable skill makes `approve` and `confirm cancel` refuse with a message before anything changes (before a service principal is created, in the approve case), and the notes say `could not check`. The owner stays `GithubConfigs.OWNER`, which limits what a wrong or malicious skill row can do to repositories of that owner; write access to `agent_skills` now also decides which repository, branch and files the bot edits, so it is as sensitive as write access to the code that opens the pull requests. The GitHub App installation lookup, when no installation id is configured, now asks for the owner's installation (`/orgs/<owner>/installation`) instead of the repository's, because the GraphQL calls of PR reminders name no repository. **Rollout:** the skills sync must have run (it does on the merge, before the image is tagged) before the image that reads it is rolled out, as for V13; an image rolled out first refuses every approval until the sync.

16. **A model review instead of coded rules (section 4.6).** Deterministic checks (`domain/access_control/request_review.py` with a note template per check in `AccessControlConfigs`) were written first and replaced, at the requester's request, by the skill and the model call of 4.6; the domain module now only builds the model's input and bounds its answer. The skill file has a part for editors above its first `---` line and the model's instructions below it. `rule_entries` (the parsed rules) was added beside `rule_emails`, which now uses it, so the rules file is read and parsed once per submission. `_within` also turns `psycopg.Error` and `DatasetNotSyncedError` into `could not check`, for the synced rows read. The skill's output limits and the bounds on the input are `AccessControlConfigs.REVIEW_*`. The model's findings are shown after the rule and before the groups lines. Review of the pull request (2026-12-15): the lookups share the deadline above (they each had a fresh 20 s before, and the principal lookup before them has no limit of its own); the repository settings are read through `access_control_lookups.skill_body` (a database error there is `could not check`, not a failed submission; the skill text is parsed by `parse_repo_settings`, which gave `skill_body` its name and made it generic); a review whose notes are not all text is left out like an email the model did not review (`could not check`, never "nothing unusual"); the notes of two entries for one email are merged. Second review (2026-12-15): the model call also runs under an overall wall-clock deadline (`access_control_lookups.within`, now public), since the SDK's timeout bounds each wait and not the whole call; an email is matched whole (never cut at the text limit of descriptive fields), so an address longer than 150 characters keeps its rules and its review. Third review (2026-12-15): the company's lists in the model's input are cut at 300 entries, so the facts the review needs about the requested value (is it a location or market code of the company, of which other companies, which tags are unknown) are computed over the complete data and given as answers, with `lists_cut` saying when a list is incomplete; the skill tells the model to use the answers, not to search the lists.

17. **Upsert and the `svc-` prefix (section 4.7, 2026-12-18).** Differences from a plain reading of 4.7: (a) *Compared by the YAML, edited as text*: `_parse_rules` reads positions from `yaml.compose` (offsets only, no node tree kept, the last four texts cached: one cancel reads the same file several times), through `rules_yaml`, which every reader of a rules text shares for the alias and depth refusals. A rule with the request's identity that can't be edited (a flow mapping, a list that holds a null item or a mapping) makes the request a second rule, as before, and `RuleUpsert.duplicated` lets the worker log a warning. (b) *Cancel works from what stays, not from the block it appended*: `remove_rules_entry`, `holds_rule` and `check_retained_rules` are gone; `data_platform_repo.remove_rule` both trims and checks (`granted_by_others` says whether the plan is "keep" or "remove"). (c) *Not changed*: `has_rule_for_principal` still judges a merged pull request by person and principal alone, so a cancel whose first attempt took a request's tags off a rule the base branch has, and whose pull request merged before the retry, is refused as merged although nothing of the request is left. (d) The lookup of an existing principal accepts `svc-<email>`, the email as it is, and the old doubled name for an email that starts with `svc-` (the first two as before this change).
18. **Fixes from the automated review of the pull request (2026-12-21).** (a) *Block scalars*: a block scalar's end mark is the start of the next line, so `_value_end` backs off the line break; before, a cancel could delete (and an upsert insert into) the next rule's first line, and the rule-count check accepted it. `_checked_removal` now also requires every rule without the request's key to read as before. (b) *Flow-safe items*: an existing item is written into a flow list as it was spelled only when it reads back as the same text there (a plain `sales,west` of a block list is three items in `[...]`), else as a double-quoted string; the request's own values follow the same rule. (c) *Retry-safe fallback*: `_holds_values` counts only the rules that can be edited, so after the request was appended next to a rule whose lists can't be read, a repeated approval changes nothing. A cancel still refuses an unreadable rule. (d) *A flow rule a cancel need not change*: `withdraw_rule` refuses a flow mapping only when it holds a value to take off; a rule of the base branch that holds nothing to take off stays, and the appended duplicate is trimmed (it keeps empty lists, it is not deleted, because the base branch still has the rule). (e) The reviewer note names the principal an approval will change: its display name when one exists (a legacy `svc-svc-` name), else `service_principal_name(email)`. (f) *Two emails, one principal*: with the prefix not doubled, `a@x` and `svc-a@x` both name `svc-a@x`. A cancel finds the approved requests that use a principal by the recorded principal id across emails (`list_approved_for_principal`), ownership (`other_request_provisioned`) is of the principal id alone, and `decision_lock` takes one principal lock per name in `service_principal_names(email)` (any two emails that can resolve to one principal share a name, so a lock), so one request's cancel can't deactivate a principal another email's request uses. (g) *Only texts in `groups` / `tags`*: an item YAML reads as a boolean, number, date or null (`true`, `123`) makes the list "not a list of texts" (the rule is appended, a cancel that must change it refuses); a requested name that would read that way is written double-quoted. (h) *Block mappings, and unrelated rules checked on upsert*: `_value_end` also ends a block mapping at its last value (a rule whose last key is `note:\n  owner: team` ended on the next rule's line, so `groups` / `tags` were inserted into it); an upsert is accepted only when every rule without the request's key reads as before, else the request is appended as before. (i) *The appended rule is checked, and written as a text*: the append is accepted only when the result parses with exactly one rule more (a file whose rules are a flow list such as `rules: []`, or that ends with a document marker, now raises `CheckUnavailableError` and nothing is written, where the concatenation did not parse). `format_rules_entry` writes `groups` and `tags` through `rules_yaml.flow_item`, like an edit, so a name such as `true` is double-quoted; before, a cancel explained a request's entry by text that read as a boolean and refused. (j) *Exact extras on a cancel*: `has_unexplained_rule` requires a rule's other keys to equal those of a rule that explains it, also when it has none, so a rule that lost a key the base branch's rule has (`expires`) is refused as edited by hand. (k) *Typed extras*: a rule's other keys are compared with their YAML type, so `enabled: false` and `enabled: "false"` differ. (l) *The append joins the right list*: besides parsing with one rule more, the new rule must be an item of the list the file's other rules are in (a file that ends with another key, such as `metadata:` after `rules: []`, is refused). A file with no rule at all gives nothing to compare with, so an append to it is accepted wherever the text ends. (m) *Nothing to change*: `open_data_access_pr` raises `NothingToChangeError` when it wrote nothing, no pull request is open and the branch's rules equal the base branch's (a Users request for values the rules already hold: GitHub refuses a pull request with no commit); `_approve` replies that the request is still pending and nothing was changed (`APPROVE_NOTHING_TO_CHANGE`). A service principal approval always writes the snapshot and is not affected. (n) *Unreadable lists refuse the approval (amends 17 (a) and 18 (c))*: a rule with the request's identity whose `groups` / `tags` are not lists of texts (`tags: plain`, a mapping, a null or boolean item) made the request a second rule that a cancel could never take off (the cancel can't read the rule it sits next to). `upsert_rule` now raises `CheckUnavailableError` for it, and the approval's pre-flight refuses with `APPROVE_RULES_UNREADABLE` when the base branch's file holds such a rule for the requester's email, before a service principal is created. A flow mapping is readable, so it keeps the append and a cancel leaves it alone. (o) *The first rule of a file*: with no rule to compare with, an append is accepted only when the text has exactly one empty place (a null, or an empty list or mapping) for a list to go; `rules: []` followed by `metadata:` has two and is refused. (p) *Identity fields are written block-safe*: `format_rules_entry` writes `display_name`, `user_email`, `principal`, the filter and scope columns and values through `rules_yaml.block_value`, which keeps a value as written only when YAML reads it back as the same text (`Store #1` would read as `Store`, `ON` as a boolean, `a: b` would break the file), else double-quoted. An append is accepted only when the rule written reads back with the request's own key and with lists that cover the request, so a retry finds it and a cancel can take it off. (q) *Coverage across flow rules*: before editing, `upsert_rule` returns the text unchanged when the readable rules with the request's key (flow mappings included) already hold every requested group and tag; a flow rule that is already satisfied no longer gets a duplicate. (r) *The pre-flight reads the ticket's branch*: `rules_have_unreadable_rule` reads the rules file of the ticket's branch when it exists and the base branch otherwise, because the upsert works on the branch; the reply (`APPROVE_RULES_UNREADABLE`) names which. (s) *The snapshot counts as a change only when it differs*: `open_data_access_pr` writes `service_principals.yaml` only when the branch's copy differs, and raises `NothingToChangeError` when nothing was written, no pull request is open and the branch equals the base branch in the rules file and, for a service principal request, the snapshot. This amends (m): a service principal approval can now be a no-op too, and answers with `APPROVE_NOTHING_TO_CHANGE_PRINCIPAL` (the principal and its groups are set up, the credentials already stored, the request still pending). (t) *Typed identity values*: a rule whose identity field is a number, boolean or date (`allowed_value: 123`, which a person may have written by hand) has no key (`_scalar` accepts only texts and nulls), so a request naming the text `123` is not that rule: it is appended as a rule of its own with the value quoted, and a cancel does not take the hand-edited rule as explained by a base rule that has the text. A rule with no key keeps a typed identity (each key field as YAML type and value), so an unchanged one on the base branch is still accounted for, and an edit of it is seen as a change by the checks of other rules; it is never a request's rule. (u) *Nothing to change is decided by the commits, not the files* (amends (m) and (s)): `open_data_access_pr` raises `NothingToChangeError` when it wrote nothing, no pull request is open and `github.commits_ahead(base, branch) == 0` (GitHub's compare of the two), so a branch left behind by an earlier no-op is still a no-op after the base branch moved on, and a snapshot an earlier approval wrote to the branch counts as a pending change even when this approval carries none. The comparison of the files' contents, `_branch_equals_base`, is gone. (v) *Null identity values*: a YAML null of an identity field (`null`, `NULL`, `~`, nothing) counts as `AccessControlConfigs.NULL_IDENTITY` in a rule's key, not as the text it is spelled with, so a request for the text `null` is never the rule of a null, and two null rules still match each other (the real file has 32, which a cancel must keep explaining). (w) *A kept branch with nothing the base lacks is brought up to it*: with no pull request open, the pre-flight (`data_platform_repo.refresh_stale_branch`) fast-forwards a ticket branch whose `commits_ahead` is 0 to the base branch's current commit, before the unreadable-rule check and before anything is provisioned, so the rules checked are the ones the publication edits, a tag the base removed since the branch was made is not read as granted, and a retry is not refused as a no-op. It is a non-forced ref update (`github.fast_forward_branch`): a branch someone pushed to between the comparison and the update is refused by GitHub (422) and kept as it is; a branch with commits of its own is not touched. (x) *A no-op after provisioning undoes it*: when `NothingToChangeError` follows the creation or reactivation of the principal (`_Resolved.owned`), `_approve` deactivates it again as after any failed approval, since a pending request has no cancel; `_deactivate_again` says what it did (`_Undo`: not owned, deactivated, kept because another approved request uses the principal, failed) and the reply says the same. A principal that was already set up stays. (y) *Several principals for one email*: when the listing holds the canonical `svc-<email>` and an older name (`svc-svc-<email>`, the bare email), the canonical one is used, whatever the order of the listing, with a warning; the pointer is trusted alone only for the canonical name, an older one makes the listing decide. (aa) *Exact values in the key*: `rule_key` no longer strips the values of its fields (only the email is stripped and lower-cased), so a quoted `" MN"` is not `MN`; the filter values are equality predicates and a request must not be merged into a rule with a different scope. Before, an upsert could add groups and tags to such a rule and report success. (ab) *A keep-chomp block scalar ends at its last blank line*: for `note: |+` the blank lines after the text are part of the value, so `groups` / `tags` are inserted after them (before them the value lost its trailing newlines), and an upsert is accepted only when the other keys of the rules with the request's identity read as before (`_matching_extras_kept`). (ac) `open_data_access_pr` is orchestration only: `_upsert_branch_rule` (read, upsert, commit; whether it wrote), `_write_snapshot`, `_ensure_pull_request` (refresh the open pull request, or open one, or `NothingToChangeError`). (ad) *The pre-flight also checks that a rule can be added*: `data_platform_repo.rules_problem` (replaces `rules_have_unreadable_rule`) returns the refusal for an unreadable list of the email's rule, and, for an email with no rule yet, for a file a probe rule can't be appended to (`rules: []`, a file that ends with another key: `APPROVE_RULES_NOT_EDITABLE`), before a principal is made; and a `CheckUnavailableError` at publication (the file changed since, or the identity the principal gave the rule made it unreadable) deactivates the principal this attempt made again, like the other refusals after provisioning, and leaves the request pending. (Amended by (ag): the request's own rule is tried, whether or not the email has a rule.) (ae) *A repeated key is refused*: `rules_yaml` rejects a key repeated in one mapping (the loader keeps the last, a walk of the nodes would also find what is under the first, so a shadowed `rules:` list could satisfy a request the effective file never grants). (af) `flow_item` and `block_value` fall back to the quoted form on a `RecursionError` too (a text such as 1000 nested brackets). (ag) *The pre-flight tries the request itself* (superseded in part by (am): the pre-flight keeps only what no principal name can change, and the request's own rule is tried once the principal is resolved; read (am) for the current split): `rules_problem(repo, verified)` dry-runs `upsert_rule` with the request as the form stored it, for every email (the probe rule is gone). A rule of the email in a flow list can't be edited, so a request with another scope has to be appended, which a flow `rules:` list does not allow; that was found only at publication, after the principal was made and given groups. The principal the approval resolves to can differ in name, which changes which rule is edited, not whether one can be added; a refusal after that is still undone by the cleanup of (ad). (ah) *An append must not change another rule*: `_appended` also requires every rule that was in the file to read as before. Adding the line break that ends a file turned a last value written as a clip block scalar (`allowed_value: |` with `MN` after it, no final newline) from `MN` into `MN\n`, a different filter, and the other checks looked only at the count and the new rule; it now raises `CheckUnavailableError`. (ai) *The whole file must read as before an append*: `_appended` also compares the parsed document before and after the line break that ends an unterminated file, so a last value outside the rules (`note: |` with `hello` after it) is not changed either. (aj) *Quoted spellings escape the line breaks YAML folds*: the double-quoted fallback of `flow_item` and `block_value` escapes U+0085, U+2028, U+2029 (read as line breaks, folded into a space) and DEL, the C1 controls, U+FFFE and U+FFFF (refused by the reader), so such a name reads back as itself. (ak) `_preflight` hands the branch refresh and the rules check to `_refresh_branch_and_check_rules`, which says it may fast-forward the retained branch. (al) *The rule is checked under the resolved identity too*: the pre-flight tries the identity the form stored, but the principal's own display name and id (`_Resolved`) are what the rule is written under, so a rule that could be edited under the first may have to be appended under the second (a flow list, a block list followed by another key). When the two differ, `_resolved_identity_refusal` runs `rules_problem` again with the resolved identity right after the principal is resolved and before credentials are stored or groups granted; a refusal deactivates a principal this attempt made or reactivated (`_deactivate_again`) and leaves one that was already set up, with nothing granted to it. A principal can't be resolved without creating or reactivating it, so that is the earliest the final identity is known. A GitHub read that fails in that check deactivates the principal this attempt made or reactivated and then propagates, like a failure of the credential write. (am) *What the pre-flight can decide, and what waits for the resolved identity* (amends (ag) and (al)): the pre-flight (`rules_problem_before_principal`) checks only what no principal name can change: a file that is not readable YAML (a refusal, not an exception, whichever branch it is on), a rule of the email with lists that are not texts, and for an email with no rule at all a file a rule can't be appended to. For an email that has a rule it no longer simulates the request under the stored identity, which could refuse an approval that edits the rule of the resolved one (a file ending with `metadata:`, a stale stored display name). The simulation with the request's own rule (`rules_problem`) runs once, under the resolved identity, before credentials and groups, with the cleanup of (al); the cost is that a request that can't be written, for an email with a rule, may create or reactivate a service principal that is then deactivated again. (an) *A publication refusal takes back the groups it added*: `add_to_groups` returns the memberships it added ({name: id}, not the ones the principal had), and when the publication raises `CheckUnavailableError` after the grant (the file changed since the resolved-identity check) `_groups_suffix` removes exactly those (`remove_from_groups`, `scim.remove_group_member`: a `remove` operation on the account SCIM proxy, which has not been run against a real workspace yet), and the reply says which were taken off or which could not be. For a principal that was already set up, whose active state is left alone (`NOT_OWNED` / `KEPT`), nothing granted by this attempt stays usable; the request stays pending. Other publication failures (a GitHub error) still leave the grant in place until a retry or a reject. (ao) `_rule_of` is assembled from `_fields_of` (offsets), `_identity_of` (key texts and typed identity) and `_extras_of`, with no change in behaviour. (ap) *The grant is all or none*: `add_to_groups` takes off the memberships it had added when a later group fails, before the error propagates (a principal that was already set up kept the first group of a failed grant, with a request that stays pending and can't be cancelled). `_approve` hands the publication and its replies to `_publish_and_reply`. Not widened to every publication failure: a failure of the last database write comes after the pull request is open, and taking the groups back there would contradict a pull request that may still be merged. (aq) *More takes-back, and a rollback that fails is said*: a no-op approval (`NothingToChangeError`) also takes back the memberships this attempt added from a principal the request owns (deactivated, kept active for another request, or not deactivatable), since the request stays pending with no cancel; a principal it does not own keeps its setup, as the reply says. `add_to_groups` raises `GroupRollbackError` (chained from the failure, naming the groups) when it could not take back what it had added, and the approval's reply names them so the reviewer removes them; what is left is not recorded anywhere, so a retry sees such a group as one the principal already had. (ar) *The first rule of a file goes where `rules` is*: with no rule to compare with, the new rule must be an item of the list of the top-level `rules` key when the file has one (`rules: [x]` followed by an empty `metadata:` took it under `metadata`); only a file with no `rules` key falls back to its single empty place. `rule_edits._holds_values` reuses `_covers`. (as) *An add whose reply was lost*: when adding a group fails, `add_to_groups` reads the principal's live groups (`_is_absent`) and rolls that group back too unless it is shown absent; a read that fails leaves it in the rollback, where a failure to take it off is named in `GroupRollbackError`. A timeout after Databricks applied the membership no longer leaves it granted without a report. (at) *Every failure before the pull request is open takes back what the attempt made usable* (amends (ap)): `_publish` is split into `_open_pull_request` and `_record_approval`; any exception of the first that is not a refusal above (the principals listing for the snapshot, GitHub) takes back the groups this attempt added and deactivates a principal the request owns, then propagates; a failure of `_record_approval`, after the pull request is open, rolls nothing back. (au) *The rollback is checked after it*: `remove_from_groups` reads the principal's live groups after the removals and names what is still there, or whose removal failed when the read fails too; `add_to_groups` rolls back the group whose add failed whatever a read says before, since a timed-out add can still complete. What completes after that read is not seen; the reply states only what is known. (av) *A rule goes into the `rules` list*: when the file has a top-level `rules` key the appended rule must be an item of its list, also when other lists hold mappings with a `user_email` (a trailing `metadata:`). (z) *Not changed*: a rule an earlier release wrote with a plain `allowed_value: 123` (or `ON`, `NO`) reads as a number or a boolean and has no key, so a cancel of that request refuses it as unexplained until the value is quoted by hand; the real rules file has no such rule and a migration of outstanding requests was judged not worth its risk. (aw) *A failed refresh of the open pull request's text*: `_ensure_pull_request` committed the rule to the branch of the ticket's open pull request and then PATCHed its title and body; a failure of the PATCH made the approval take back the groups and the principal while the rule stayed mergeable. The rule is already on the branch, so the failure is logged and the pull request is recorded as it stands: only its title and body stay stale until the next request on the ticket refreshes them. (ax) *Rules are the items of the `rules` list*: when the file has a top-level `rules` key, `_parse_rules` reads only the mappings that are direct items of that list (none when the key does not hold a list), so a `metadata:` entry with a request's identity is neither edited, nor counted as the grant, nor explained away in a cancel; a file with no `rules` key (rules under other keys, a bare entry text) is read as before. *Not done*: a membership whose add timed out and completed after the rollback's last read is not seen; closing it needs the principal and group ids persisted and reconciled across restarts (a table and a job, which want their own PRD requirement), so it stays a known gap. (ay) *The rule is the last write*: `open_data_access_pr` writes the principals snapshot before the rule, so a snapshot that fails leaves no rule on the branch of an open pull request; after the rule only the refresh of the pull request's text remains, which (aw) tolerates. A snapshot written before a failed rule write stays on the branch: it is an audit file and grants nothing, and the next request on the ticket rewrites it. (az) *Incomplete take-back is logged*: `_groups_suffix` logs the request id, principal id and the groups still granted when `remove_from_groups` names any, since the reply is dropped when the failure that called for the clean-up goes on to RQ. (ba) `_publish_and_reply` was split: `_open_pull_request_or_undo` holds the publication and its three compensations. (bb) *Merge keys*: `_check_shape` refuses a `<<` key (plain or tagged `!!merge`), as it does aliases: the loader flattens the merged mapping into the node tree ahead of an explicit key of the same name, which wins, so a walk of the nodes (`_rules_value`, `_parse_rules`) could pick a `rules` list the file does not mean. A quoted `"<<"` is an ordinary key. (bc) *A snapshot written before a failed rule write is put back* (`_restore_snapshot`, best effort: a failure of the restore is logged and the original failure goes on), since on an open pull request it is mergeable and describes a principal state the approval takes back; a snapshot that already held the new content is not touched. Not done: one commit for both files (it needs the Git data API; the client has only the contents API), so a restore that itself fails leaves the snapshot stale until the next request on the ticket. (bd) *Everything the attempt wrote is taken back*: (bc) generalised. `open_data_access_pr` records each file it wrote with what it held before (`_Written`) and, when anything after the first write fails (the rule write, the pull request creation), puts them back last write first (`_take_back`: the earlier content, or a delete for a file that did not exist, `github.delete_file`), so a branch that is reused by a later request on the ticket does not carry a rule or snapshot of an approval whose principal and groups were undone. Best effort, each file logged when it can't be restored. (be) *Creation with a lost reply*: when `create_pull_request` fails, the branch is looked up once; an open pull request on the settings' base branch is used as the result (the rule is in it, and the approval is recorded against it), nothing is put back. When the lookup fails too, the files are put back (a pull request that exists without the rule is the safe side: nothing grants the access, and the retry writes the rule again). (bf) *Ambiguous writes and the clean-up's own safety*: each file write is recorded (`_Written`: path, content before, content written) before it is sent, since a write can commit and still fail on the way back. `_take_back_file` reads the file first: one that still holds what it held before has nothing to undo (the write never landed); one that holds what this attempt wrote is restored (or deleted) against the sha just read, so a change made in between is refused by GitHub; one that holds anything else was changed by someone since and is logged at error level and left as it is. The snapshot is written against the version read (`expected_sha`). *Not done*: blocking further publication on the ticket until an unresolved restore is confirmed (it needs the unresolved state stored); a restore that fails or conflicts is logged, and the retry of the same request is idempotent. (bg) *A retry that fails after publication keeps what makes the rule grant*: when the generic handler of `_open_pull_request_or_undo` runs, `_rule_already_published` asks whether the ticket's open pull request already holds every group and tag of the request (`data_platform_repo.rule_in_open_pull_request`); if so (an earlier attempt opened the pull request and failed in `_record_approval`) the groups and principal are not taken back and the failure goes on to RQ; a failed check counts as not published (taking access back is the safe side). The other pre-publication handlers (`_resolved_identity_refusal`, `_store_credentials_and_grant`) read GitHub before anything is written and are not given this check: a retry that fails there fails on a GitHub read the check would need too. (bh) *Two systematic checks stand in for finding these one review comment at a time*: `tests/domain/access_control/test_rule_edits_random.py` writes 700 differently laid-out rules files (block and flow lists, quoted and plain values, comments, block scalars, flow-mapping rules, trailing keys, no final newline) and checks that an upsert either refuses or changes nothing but the request, is idempotent, and that a cancel takes it back to the original data; `tests/service/access_control/test_approve_faults.py` runs the whole approval on in-memory Databricks and GitHub, makes each call fail in turn (refused, or taking effect and still raising) and checks that what is left is either everything the approval grants or nothing of it, that a retry finishes it, and that a second failure in the clean-up still lets a retry finish. Neither found a defect in the code at the time they were added. What they do not cover is the known gap of a timed-out group add that takes effect after the rollback's last read, and the Databricks SCIM `remove` body (never run against a real workspace). (bi) *A retry after the published pull request was merged*: when an earlier attempt published the request and failed in `_record_approval`, and its pull request was merged before the retry, the retry finds nothing to change (the base holds the rule) and would have deactivated the principal the live rule needs. `NothingToChangeError` now first asks `data_platform_repo.merged_publication` (`github.find_landed_pull_request`: the ticket branch's most recent merged pull request into the base branch; its rules read at the commit it produced must hold every group and tag of the request in a rule with its key); when it does, the approval is recorded against that pull request, the principal and groups stay, and the reply says it was already published and merged (`APPROVE_ALREADY_MERGED`). A lookup that fails, or finds nothing, leaves the refusal and the take-back as before; the lookup does not depend on owning a principal (a request for a user, or for a principal that was already set up, is recorded the same way; only the deactivation depends on ownership), and a lookup that fails propagates with nothing taken back. (bj) *Undo only on a confirmed absence of publication* (amends (bg)): `_publication_may_exist` replaces `_rule_already_published` and is asked before every undo that follows a failure in a retry: the generic handler of `_open_pull_request_or_undo`, the failed GitHub read of `_resolved_identity_refusal`, and the generic failure of `_store_credentials_and_grant`. It is true when the request's rule is in the ticket's open pull request or in a merged one (`merged_publication`), and **also when the check itself fails** (this reverses (bg), where a failed check counted as not published): access taken from a live rule costs more than a failed approval's principal left active until the retry, and the failure is logged at error level. A first attempt in which GitHub is down for both the step and the check keeps its principal active; it holds no PR and the reviewer sees the error. The fault suite gained every-fault-in-a-retry cases (open and merged), which found the credential-store case. (bk) *A merged pull request counts only if it is newer than the request* (amends (bi) and (bj)): a ticket id can be reused, and a historical merge whose snapshot holds the rule (inherited from the base, or granted by an earlier use of the ticket) is no publication of a request made later, so `merged_publication` takes `since` (the request's `created_at`) and `github.find_landed_pull_request` returns only a merged pull request opened at or after it. A tighter link (an identifier of the attempt carried in the pull request) would need that identifier stored with the request; not done. (bl) *An existing pull request must still be open when the rule is on its branch*: `_ensure_pull_request` reads the state of the pull request it found at the start before refreshing and returning it; one merged or closed meanwhile has not taken the rule, so a new pull request is opened for the branch instead (the snapshot and rule are still two commits, since the client has only the contents API; the window between them is now closed by this check rather than by one commit). *Not done*: persisted incomplete-rollback state per ticket (a failed restore is only logged). *Not done (a known gap, same class as (ax) and (bf))*: when the pull request creation fails, the restore of the rule also fails, and a later approval of another request on the ticket upserts onto that branch, the earlier request's grants can be published with it; closing it needs an unresolved-restore state persisted per ticket (a table), which wants its own PRD requirement. The failed restore is logged at error level with the file and branch.

Size: this RFC has 26 acceptance criteria, over the guideline of about 15. The synced-datasets part (AC-3, AC-4, AC-20 to AC-24, and the "Form Option Data" section with its runbook) is a candidate to split into its own RFC later, with this RFC then depending on it for the form's options. It is not split now: a retrofit does not restructure.

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-07 | Re-organised under the RFC template, header and numbering added; alternatives, failure behaviour, cross-cutting concerns, rollout rollback, acceptance criteria, risks, decision and implementation notes added; text corrected to match the code (section 11) | Retrofit to the PRD-first workflow; serves PRD-002 |
| 2026-12-13 | Added section 4.5 (draft), alternatives K to M and AC-27 to AC-33; header updated. Nothing above was changed | PRD-002 FR-22 to FR-25 (a request with `)` in the email passed the form on 2026-12-10). Section 4.5 stays a Draft until PRD-002's additions are `Approved` and the code ships; then this RFC's status line is restored to `Implemented` |
| 2026-12-13 | Section 4.5 and AC-27 to AC-33 accepted by hungnguyen (PRD-002 FR-22 to FR-25, NFR-15, NFR-16 are `Approved`). Cold read not done (no clean-context reader) | Review of the additions |
| 2026-12-13 | Section 4.5 implemented; implementation notes 11 to 14 added; status back to `Implemented` | Code for PRD-002 FR-22 to FR-25, NFR-15, NFR-16 |
| 2026-12-13 | Implementation note 15: repository, base branch and file paths read from the `data-platform-repo` skill | Requested by hungnguyen: these values change over time, and a skill sync needs no deploy |
| 2026-12-15 | Added section 4.6 (reviewer notes from a model guided by a skill), alternatives N and O, AC-34 to AC-36, implementation note 16; header updated; alternative M's outcome updated | PRD-002 FR-33, NFR-18, D16 (requested by hungnguyen). Not yet reviewed by the data platform owner; the open question on who owns the skill's text is in PRD-002 section 13 |
| 2026-12-15 | Section 4.6 and implementation note 16 updated after an automated review: shared deadline for the advisory lookups, repository settings read through the bounded lookups, strict note parsing | Review of the pull request |
| 2026-12-18 | Added section 4.7 (upsert of the rules file, `svc-` prefix), alternatives P to R, AC-37 to AC-39, implementation note 17; header updated | PRD-002 FR-36, FR-37, D18 (requested by hungnguyen). Not yet reviewed by the data platform owner |
| 2026-12-21 | Implementation note 18 and the failure behaviour of section 4.7 updated after an automated review of the pull request (block scalars, flow-safe items, retry-safe fallback, flow rules in a cancel, principal name in the note) | Review comments on the pull request |
