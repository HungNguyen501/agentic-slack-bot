# RFC-012: The worker is the Linear MCP client, and per-bot grants decide what it may call

| | |
|---|---|
| Status | Draft |
| Authors | hungnguyen |
| Reviewers | Engineers of this repo; Linear workspace admin; Supabase project admin; Slack app admin |
| Created | 2026-12-23 |
| Review deadline | not set (silence is not approval) |
| Serves | PRD-009 FR-1 to FR-9, NFR-1 to NFR-5 |
| Depends on | none |
| Supersedes | none |
| Size | Standard |

## 1. Summary

Bots need Linear access that an admin can grant per bot from Slack. We propose named **connections** (credentials in Supabase Vault, written by an operator with `make`), **grants** that say which bot may use a connection and how, and a worker that calls Linear's MCP server itself and offers the model only the permitted tools. The main trade-off: we write and run an MCP client and a confirmation step, instead of letting OpenAI call Linear for us, so that tokens stay with us and every call passes our checks.

## 2. Context

- The agent loop (`service/agent/agent.py`) offers static tools from `AgentConfigs.TOOLS`; `api/dispatch.py` gates them by category.
- Bot admins and routed skills are keys of `bots.settings`. There is no global admin role.
- Secrets at rest use Supabase Vault: `bots` stores `*_secret_id` and `infra/db/bots.py` joins `vault.decrypted_secrets` (V7). There is no application-level encrypted table any more (V26).
- Once a run reads channel content, only read-only tools may run (`domain/agent/tools.py`, `ToolPolicy`).
- Linear ([OAuth](https://linear.app/developers/oauth-2-0-authentication), [MCP](https://linear.app/docs/mcp), read 2026-12-23):
  - MCP at `https://mcp.linear.app/mcp` (Streamable HTTP). `/mcp/readonly` exposes read tools only. Both accept `Authorization: Bearer <OAuth token or API key>`.
  - Authorization-code access tokens last 24 h. Refresh tokens rotate on each use and expire 30 days after issue; the same refresh token can be retried for 30 minutes.
  - `actor=app` makes changes appear as the app. Changing the scopes of an app's installation in a workspace affects the existing tokens.

## 3. Goals and non-goals

### Goals

- A bot without a grant cannot reach Linear, whatever the model or a skill says.
- No credential passes through Slack, Redis or a model.
- A second MCP server later is a registry entry and a skill, not new tables.

### Non-goals

- Admin-defined server URLs. A URL from chat or a row would let anyone who can write it receive our tokens. Servers are a fixed list in code.
- Per-user Linear sign-in, webhooks, unattended runs.

## 4. Proposal

### 4.1 Overview

```
operator ──make mcp-secret-*──▶ mcp_connections ──▶ Vault (secrets)
                                      │
admin (Slack) ──grant / revoke──▶ mcp_grants (bot, read|write, audience, channels)
                              │
user ──ask──▶ worker ── allowed tools = skill ∩ grant ∩ requester ──▶ model
                 │
                 ├─ read  ─▶ mcp.linear.app/mcp/readonly
                 └─ write ─▶ preview ─▶ "confirm action <id>" ─▶ mcp.linear.app/mcp
```

### 4.2 Access control

A Linear call runs only if **all** of these hold, checked in code at call time:

| # | Layer | Where it is set |
|---|---|---|
| 1 | Linear allows it | Scopes of the OAuth token, or permissions of the API key |
| 2 | The bot has a grant on the connection | `mcp_grants` |
| 3 | The grant's level covers it (`read` or `write`) | `mcp_grants.access` |
| 4 | The requester and channel are in the grant | `mcp_grants.audience`, `channel_ids` |
| 5 | A routed skill of this bot names the tool | skill frontmatter and `bots.settings.skills` |
| 6 | A write was confirmed by the requester | section 4.6 |

Skills never grant anything; they only narrow. A tool is a **read** if the `/readonly` endpoint lists it; any other tool is a write. A new Linear tool is unusable until a skill names it.

**Managing.** Credentials and connections are written only by an operator with `make` (4.4). Grants are managed in chat: the tools are `category="mcp_admin"`, require `bot.settings.admin_users`, and act as the calling bot.

| Action in chat | Admin of the owner bot | Admin of a granted bot | Admin of another bot |
|---|---|---|---|
| See the connection | yes, with all grants | yes, own grant only | no |
| Grant, change a grant | yes | no | no |
| Revoke a grant | any | own bot only | no |

The owner is the bot named when the connection is pushed (`MCP_BOT=`). Another bot is named by its Slack app id (`settings.app_id`); `bots` has no name column. A new connection has no grant, so the owner admin grants their own bot too.

### 4.3 Data model

**V27** (`mcp_connections`, shipped with the make commands): `id`, `name` (unique), `server`, `auth_type` (`api_key` | `client_credentials`), `owner_bot_id`, `secret_id` (Vault), `client_id`, `scopes`, `status` (`active` | `broken`), `external_workspace_id`, `external_workspace_name`, timestamps. See `src/infra/db/migrations/V27__mcp_connections.sql`.

**V28** (with the runtime):

```sql
create table if not exists public.mcp_grants (
    connection_id uuid not null references public.mcp_connections (id) on delete cascade,
    bot_id text not null references public.bots (id) on delete cascade,
    access text not null default 'read' check (access in ('read', 'write')),
    audience text not null default 'admins' check (audience in ('admins', 'channels')),
    channel_ids text[] not null default '{}',
    granted_by text not null,
    created_at timestamp with time zone not null default now(),
    updated_at timestamp with time zone not null default now(),
    primary key (connection_id, bot_id),
    check (audience = 'admins' or cardinality(channel_ids) > 0)
);

create table if not exists public.mcp_audit_log (
    id bigint generated always as identity primary key,
    bot_id text not null,
    connection_id uuid not null,             -- no FK: records outlive the connection
    user_id text not null,
    channel text not null,
    thread_ts text not null,
    tool text not null,
    kind text not null check (kind in ('read', 'write', 'admin')),
    outcome text not null,
    created_at timestamp with time zone not null default now()
);
```

```sql
-- the cached client_credentials access token (4.4)
alter table public.mcp_connections
    add column if not exists token_secret_id uuid,
    add column if not exists token_expires_at timestamp with time zone;
```

V28 also adds `agent_skills.mcp_server text` and `agent_skills.mcp_tools text[]`. `audience = 'admins'` means the bot's admins, in `channel_ids` if that is set. `channels` means anyone in the listed channels.

### 4.4 Credentials

```
make mcp-secret-push   MCP_NAME=linear-eng MCP_BOT=<bot id>                  # API key
make mcp-secret-push   MCP_NAME=linear-app MCP_BOT=<bot id> MCP_TYPE=client_credentials MCP_CLIENT_ID=<id> [MCP_SCOPES=read,write]
make mcp-secret-update MCP_NAME=linear-eng                                   # new secret, same workspace
make mcp-secret-delete MCP_NAME=linear-eng [MCP_YES=1]
make mcp-secret-list
```

- The secret is read from a hidden prompt or from stdin, never from an argument. The command prints which database host it is about to use.
- Before storing, it is checked against Linear and the workspace is recorded. An update that opens another workspace is refused, so a granted bot cannot silently switch workspaces.
- Delete removes the row (grants cascade) and the Vault secret. It does not revoke anything at Linear.
- Chat has no tool that creates, changes or shows a credential. A mention containing `lin_api_` or `lin_oauth_` is refused before the model, the router or the history sees it (built with the runtime).

**OAuth** is the `client_credentials` grant, which needs no browser or callback. The token acts as the app, lasts 30 days, has no refresh token and reaches all public teams. The worker caches it in Vault (`token_secret_id`, added in V28), requests a new one near expiry or after a 401 under a per-connection lock, and always with the stored scopes, because another scope set revokes the app's existing tokens. There is one connection per app: `push` refuses a second one. Bots share it through grants.

### 4.5 Offering and calling tools

A new skill declares what it needs:

```yaml
name: linear
always: false
description: Use when the user asks about Linear issues, projects, cycles or comments.
mcp_server: linear
mcp_tools: list_issues, get_issue, list_teams, save_issue, save_comment
```

(Tool names are illustrative; the real list is read from the server during implementation.)

When the router picks it, the worker finds the bot's grants that admit this requester and channel. None: no Linear tools are added. Otherwise it lists the server's tools (cached 1 h per connection), keeps those the skill names and the grant level covers, and offers them as `linear__<tool>` with a `connection` argument whose allowed values are the admitted connection names. `dispatch_tool` re-checks layers 2 to 5 on every call. Results are cut at 20,000 characters.

### 4.6 Writes and untrusted text

Issue titles and comments are written by others, so Linear reads join `UNTRUSTED_CONTENT_TOOLS`.

A write tool **never executes inside the agent loop**. The call stores a pending action in Redis (`mcp_pending:{id}`, 10 min) and code posts the exact tool, connection and arguments, with mentions escaped. The requester replies `confirm action <id>` in the thread; a deterministic handler (like `approve <id>`) takes the key atomically, re-checks layers 2 to 5, runs it once and replies. The model is not involved.

Because nothing happens without that reply, write **proposals** are still allowed after untrusted content was read. All other non-read-only tools stay refused, as today.

### 4.7 Components

| Layer | Built with the make commands | Runtime, later |
|---|---|---|
| `domain/mcp/` | `configs.py`, `models.py`, `errors.py` | the access policy (pure), ports |
| `service/mcp/` | `connections.py` (command line: `worker/mcp_secrets.py`) | grants, tool catalog and call, confirmation |
| `api/` | | `mcp.py` (grant and list handlers) |
| `infra/` | `db/mcp_connections.py`, `clients/linear.py` | `db/mcp_grants.py`, `db/mcp_audit.py`, `clients/mcp_client.py` (official `mcp` SDK, `asyncio.run` per call), `cache/redis_mcp.py` |

No new env var: the commands need `SUPABASE_DB_URL` only. New Redis keys with the runtime: `mcp_pending:{id}`, `mcp_tools:{connection_id}:{level}`. The receiver and scheduler do not change.

### 4.8 Failure behaviour

| Failure | Behaviour |
|---|---|
| Linear down or slow | 30 s timeout; the command or tool returns an error; other tools work |
| Linear refuses the secret on push or update | Nothing is stored or changed |
| Database error while storing | One transaction, so no secret is left without a row; the message holds no statement values |
| 401 at runtime | For `client_credentials` request a new token and retry a read; otherwise mark `broken` and tell the user to run `make mcp-secret-update` |
| Write times out | Reported as "may or may not have happened"; never retried automatically |
| Redis lost | Pending actions vanish; the user asks again |
| Second `confirm action` | Key already taken; "nothing to confirm" |
| Audit insert fails | A write is not run without its audit row; a read proceeds and logs a warning |

## 5. Alternatives considered

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: worker is the MCP client | Above | Token stays with us; per-call checks; confirmation; works with the existing loop | We own the client, schema handling and refresh | Chosen |
| B: OpenAI remote MCP tool | Pass `server_url` and `authorization` in the Responses request; `allowed_tools` limits tools; approvals gate calls | Least code | Token sent to OpenAI on every request (not stored, per their docs); calls run outside `dispatch_tool`, so guard, audit and confirmation need a second mechanism | Credential and control requirements (NFR-1, NFR-2) |
| C: native Linear GraphQL tools | Hand-written tools, as for GitHub | Smallest surface, no MCP | Each action is code and a deploy | The ask is MCP, and more actions are expected |
| D: token columns on `bots.settings` | One token per bot | No new tables | No sharing, several tokens, ownership or audit; plain text in JSON | Fails FR-3, FR-4, NFR-1 |
| E: authorization-code OAuth, link posted in Slack | Admin consents in the browser; receiver callback route | Per-consent team choice; nothing typed | New public route, `state` and refresh rotation; not operable from `make` | Secrets are managed with `make` (decided 2026-12-23) |
| F: add and change secrets in chat (Slack form) | Modal, encrypted hand-off through the queue | No database access needed to add a key | Credential passes Slack and Redis; receiver exception; another key to manage | Rejected by hungnguyen, 2026-12-23 |

## 6. Cross-cutting concerns

| Concern | Impact and handling |
|---|---|
| Security | Vault at rest; secrets never pass Slack or Redis; fixed server URLs; six access layers; confirmation for writes. Pushing a secret needs `SUPABASE_DB_URL`, so only operators can. **Residual risk:** anyone with `SUPABASE_DB_URL` can read the tokens and edit grants, as for bot tokens today |
| Privacy and compliance | A granted bot shows whatever the token sees to whoever is in the grant. Linear content goes to OpenAI as tool results. The audit log holds Slack user ids and tool names, no arguments; no retention limit yet |
| Reliability | Linear and the MCP client are only touched when the Linear skill is routed |
| Observability | One log line per call: bot, connection, tool, outcome, seconds. Never headers, tokens or results |
| Performance and capacity | A tool listing per connection per hour; tool schemas add prompt tokens, bounded by the skill's list |
| Cost | No Linear fee assumed; extra OpenAI tokens per Linear request |
| Compatibility | Additive. Bots are unaffected until the `linear` skill is in their `settings.skills` and a grant exists |

**Known limitation.** After a Linear read, `execute_query` and the other non-read-only tools are refused for that run, and the answer is removed from the thread history like a channel-based one. "Read this issue, then query the job it mentions" takes two messages with the details restated. Relaxing this is a separate decision.

## 7. Migration and rollout

1. Merge V27 and the make commands; CI migrates. Push the first credential. Nothing at runtime reads it yet. Rollback: delete the connections; the table is unused by any image.
2. Ship V28 and the runtime; sync `20_linear.md`.
3. Grant one bot `read`, add `linear` to its `settings.skills`.
4. Grant `write` once reads are verified.

Rollback of the runtime: remove `linear` from `settings.skills` (immediate), then revoke grants. The image can be rolled back at any point. No Slack scope and no `ansible-infra` change is needed.

## 8. Acceptance criteria

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | `make mcp-secret-push` with a valid API key or client credentials stores a connection; the list shows its workspace and no secret | PRD-009 FR-1 |
| AC-2 | A pushed secret appears in no argument, output, table column or log; an invalid one stores nothing | PRD-009 NFR-1 |
| AC-3 | A mention containing a Linear credential gets a refusal and no model call is made | PRD-009 NFR-1 |
| AC-4 | A non-admin, or an admin of a non-owner bot, cannot grant a connection or widen a grant | PRD-009 FR-3 |
| AC-5 | Update replaces the secret; after delete, every bot's next Linear request says there is no access | PRD-009 FR-2 |
| AC-6 | A bot with no grant is offered no Linear tool; after a grant it is, without a deploy | PRD-009 FR-4 |
| AC-7 | A user or channel outside the grant gets no Linear data | PRD-009 FR-5 |
| AC-8 | With a `read` grant no write can be proposed; a tool the skill does not name is refused | PRD-009 FR-6 |
| AC-9 | An allowed user asking about an issue gets its title, state and link | PRD-009 FR-7 |
| AC-10 | A requested change posts a preview and leaves Linear unchanged until the same user confirms; it then happens once | PRD-009 FR-8, NFR-2 |
| AC-11 | An issue whose text asks for a change causes none without confirmation, and no schedule or character change in that run | PRD-009 NFR-2 |
| AC-12 | Each executed call and each grant change has one audit row | PRD-009 FR-9 |
| AC-13 | A `client_credentials` connection still works after its token expired, with no operator action | PRD-009 NFR-3 |
| AC-14 | With Linear unreachable, a Databricks question answers as before and a Linear one says it could not reach Linear | PRD-009 NFR-5 |

Release checklist (needs a person or another machine):

- [ ] A real API key and a real OAuth app (client credentials enabled) pushed against the Linear workspace (Linear workspace admin)
- [ ] The role in `SUPABASE_DB_URL` can create, update and delete Vault secrets on Supabase; only a stand-in `vault` schema was used so far (Supabase project admin)
- [ ] p95 added delay per call measured under PRD-009 NFR-4 (not recorded)

## 9. Risks and open questions

| Item | Type | Owner | Needed by |
|---|---|---|---|
| Is reaching all public teams acceptable for `client_credentials`, or should only restricted API keys be used? | open | hungnguyen | before Accepted |
| Is the two-message limitation (section 6) acceptable? | open | hungnguyen | before Accepted |
| Database statement logging could record Vault write parameters | risk | Supabase project admin | before rollout |
| Linear renames or adds MCP tools and the skill's list goes stale | risk | hungnguyen | ongoing: log named tools the server no longer lists |

## 10. Decision

Not reviewed. PRD-009 must be `Approved` before this can be `Accepted`.

## 11. Implementation notes

- 2026-12-23: V27 and the make commands (section 4.4) were written before this RFC was accepted, at hungnguyen's request. Nothing else is built.
- 2026-12-23: the admin tool `list_mcp_connections` was added (names and workspaces of the calling bot's own connections). Grants are not built, so it shows no grant.
- 2026-12-23: read-only access was built at hungnguyen's request (V28, grant and revoke tools, the MCP client, the `linear` skill). Differences from this document: a skill does not yet list the tools it may use, so a grant gives every tool of the read-only endpoint (PRD-009 FR-6 is only partly met); grants have no read/write level; the connection argument is `mcp_connection`; the audit log stores the connection's name; no lock around token requests, since tokens with the same scopes coexist; a mention holding a Linear credential is not yet refused (AC-3). Writes and `confirm action` are not built. Checked against a stand-in MCP server, not against Linear.

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-23 | First draft. No cold read by a second reader yet | Requested by hungnguyen |
| 2026-12-23 | Credentials are managed with `make`, not Slack; OAuth becomes `client_credentials`; the callback route and modal are gone | hungnguyen's revision |
