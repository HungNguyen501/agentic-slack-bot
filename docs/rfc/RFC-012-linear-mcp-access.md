# RFC-012: The worker is the Linear MCP client, and per-bot grants decide what it may call

| | |
|---|---|
| Status | Accepted |
| Authors | hungnguyen |
| Reviewers | Engineers of this repo; Linear workspace admin; Supabase project admin; Slack app admin |
| Created | 2026-12-23 |
| Review deadline | n/a (accepted 2026-12-24) |
| Serves | PRD-009 FR-1, FR-2, FR-5 to FR-7, FR-9 to FR-11, NFR-1, NFR-3 to NFR-6 |
| Depends on | none |
| Supersedes | none |
| Size | Standard |

## 1. Summary

Bots need Linear access that is granted per bot. We propose named **connections** (credentials in Supabase Vault) and **grants** that say which bot may use a connection, who of its users, and whether it may write, both set by an operator with `make`, and a worker that calls Linear's MCP server itself and offers the model only the permitted tools. The main trade-off: we write and run an MCP client, instead of letting OpenAI call Linear for us, so that tokens stay with us and every call passes our checks.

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
operator ──make mcp-grant─────▶ mcp_grants (bot, audience, channels, write)
user ──ask──▶ worker ── allowed tools = linear skill ∩ grant ∩ scopes ──▶ model
                 ├─ read  ─▶ mcp.linear.app/mcp/readonly
                 └─ write ─▶ mcp.linear.app/mcp
```

### 4.2 Access control

A Linear call runs only if **all** of these hold, checked in code at call time:

| # | Layer | Where it is set |
|---|---|---|
| 1 | Linear allows it | Scopes of the OAuth token, or permissions of the API key |
| 2 | The bot has a grant on the connection | `mcp_grants` |
| 3 | The requester and channel are in the grant | `mcp_grants.audience`, `channel_ids` |
| 4 | The bot's `linear` skill is loaded for the request | `bots.settings.skills` |
| 5 | For a create or edit: the grant allows writing, and the connection is by client credentials with a write scope | `mcp_grants.can_write`, `mcp_connections.scopes` |

A tool is a **read** if the `/readonly` endpoint lists it. From the full endpoint only `create_*`, `save_*` and `update_*` tools are added as writes, so nothing named for deleting, archiving or merging is offered.

**Managing.** Credentials and grants are written only by an operator with `make` (4.4). Chat has one tool, `list_mcp_connections` (`category="mcp_admin"`, bot admins only), which shows the connections granted to the calling bot. A connection has no owner bot.

### 4.3 Data model

- **V27** `mcp_connections`: `id`, `name` (unique), `server`, `auth_type`, `secret_id` (Vault), `client_id`, `scopes`, `status`, the workspace's id and name. Its `owner_bot_id` was dropped by V30.
- **V28** `mcp_grants` (`connection_id`, `bot_id`, `audience` `admins` | `channels`, `channel_ids`, `granted_by`) and `mcp_audit_log` (bot, connection name, user, channel, thread, tool, outcome); the cached app token (`token_secret_id`, `token_expires_at`).
- **V29** `mcp_connections.secret_version`, `mcp_audit_log.detail`.
- **V31** `mcp_grants.can_write` (default false), `mcp_audit_log.target` (the issue a call was about).

`audience = 'admins'` means the bot's admins. `channels` means anyone in the listed channels.

### 4.4 Credentials

```
make mcp-secret-push   MCP_NAME=linear-eng                                   # API key
make mcp-secret-push   MCP_NAME=linear-app MCP_TYPE=client_credentials MCP_CLIENT_ID=<id> [MCP_SCOPES=read,write]
make mcp-secret-update MCP_NAME=linear-eng                                   # new secret, same workspace
make mcp-secret-delete MCP_NAME=linear-eng [MCP_YES=1]
make mcp-secret-list
make mcp-grant         MCP_NAME=linear-app MCP_BOT=<bot id> [MCP_CHANNELS=C1,C2] [MCP_WRITE=1]
make mcp-revoke        MCP_NAME=linear-app MCP_BOT=<bot id>
```

- The secret is read from a hidden prompt or from stdin, never from an argument. The command prints which database host it is about to use.
- Before storing, it is checked against Linear and the workspace is recorded. An update that opens another workspace is refused, so a granted bot cannot silently switch workspaces.
- Delete removes the row (grants cascade) and the Vault secret. It does not revoke anything at Linear.
- Chat has no tool that creates, changes or shows a credential. A mention containing `lin_api_` or `lin_oauth_` is refused before the model, the router or the history sees it (built with the runtime).

**OAuth** is the `client_credentials` grant, which needs no browser or callback. The token acts as the app, lasts 30 days, has no refresh token and reaches all public teams. The worker caches it in Vault (`token_secret_id`, added in V28), requests a new one near expiry or after a 401 under a per-connection lock, and always with the stored scopes, because another scope set revokes the app's existing tokens. There is one connection per app: `push` refuses a second one. Bots share it through grants.

### 4.5 Offering and calling tools

When the `linear` skill is in the prompt and a person asked, the worker finds the bot's grants that admit them in this channel, lists each connection's tools (cached 1 h per connection) and offers them as `linear__<tool>` with a `mcp_connection` argument limited to the admitted connections; write tools list only connections where 4.2 layer 5 holds. Every call checks the grant, and for a write layer 5, again. A request is also held to the connections it was offered, by id: if a name is deleted, added again (perhaps for another workspace) and granted while the request runs, its calls are refused, so nothing read from the old connection reaches the new one. Results are cut at 20,000 characters.

### 4.6 Writes and untrusted text

A create or edit runs inside the agent loop, without a confirmation step.

- Issue titles and comments are written by others, so after a Linear read only read-only tools and Linear's write tools may run. After channel or file content, no write may.
- Once one connection has been read in a run, writes through any other are refused.
- A write gets its audit row (`attempted`) before it is sent; if that fails, nothing is sent. The row is then finished as `ok`, `error`, `failed` or `unknown`.
- A write that went out is never retried. A failure after that point is reported as "may or may not have been made".
- The audit rows of a thread's writes (tool, issue, connection) through connections the requester may use there are given to the model on the next request in the thread and added to the error reply, so a retry or follow-up does not repeat them. Someone without that connection is not told, so could repeat the change through another one.

**Residual risk:** text in an issue can steer the model into an unwanted edit in the same workspace, which others may then see wherever Linear syncs it.

### 4.7 Components

| Layer | Modules |
|---|---|
| `domain/mcp/` | `configs.py`, `models.py`, `errors.py`, `policy.py` (who a grant admits), `linear/` (Linear's constants and which tools write) |
| `service/mcp/` | `connections.py`, `grants.py`, `tools.py` (offer, call, the thread's changes) |
| `api/` | `mcp.py` (`list_mcp_connections`) |
| `infra/` | `db/mcp_connections.py`, `db/mcp_grants.py` (grants and audit), `clients/linear.py`, `clients/mcp_client.py` (official `mcp` SDK, `asyncio.run` per call), `cache/redis_mcp.py` |
| entry points | `worker/mcp_secrets.py` (the `make` commands) |

No new env var. One Redis key: `mcp_tools:{connection_id}`. The receiver and scheduler do not change.

### 4.8 Failure behaviour

| Failure | Behaviour |
|---|---|
| Linear down or slow | 30 s timeout; the tool returns an error; other tools work |
| The write tools cannot be listed | The read tools are offered; nothing is cached |
| Linear refuses the secret on push or update | Nothing is stored or changed |
| Database error while storing | One transaction, so no secret is left without a row; the message holds no statement values |
| 401 at runtime | For `client_credentials` request a new token and try once more, except a write that already went out |
| Write times out | Reported as "may or may not have been made"; never retried |
| Audit insert fails | A write is not sent; a read proceeds and logs a warning |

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
| Security | Vault at rest; secrets never pass Slack or Redis; fixed server URLs; five access layers; writing opt-in per grant, without confirmation (4.6). Pushing a secret needs `SUPABASE_DB_URL`, so only operators can. **Residual risk:** anyone with `SUPABASE_DB_URL` can read the tokens and edit grants, as for bot tokens today |
| Privacy and compliance | A granted bot shows whatever the token sees to whoever is in the grant. Linear content goes to OpenAI as tool results. The audit log holds Slack user ids and tool names, no arguments; no retention limit yet |
| Reliability | Linear and the MCP client are only touched when the Linear skill is routed |
| Observability | One log line per call: bot, connection, tool, outcome, seconds. Never headers, tokens or results |
| Performance and capacity | A tool listing per connection per hour; tool schemas add prompt tokens, bounded by the skill's list |
| Cost | No Linear fee assumed; extra OpenAI tokens per Linear request |
| Compatibility | Additive. Bots are unaffected until the `linear` skill is in their `settings.skills` and a grant exists |

**Known limitation.** After a Linear read, `execute_query` and the other non-read-only tools except Linear's own are refused for that run, and the answer is removed from the thread history like a channel-based one. "Read this issue, then query the job it mentions" takes two messages with the details restated.

## 7. Migration and rollout

1. Merge V27 and the make commands; CI migrates. Push the first credential. Nothing at runtime reads it yet. Rollback: delete the connections; the table is unused by any image.
2. Ship V28 and the runtime; sync `20_linear.md`.
3. Grant one bot `read`, add `linear` to its `settings.skills`.
4. Grant with `MCP_WRITE=1` once reads are verified.

Rollback of the runtime: remove `linear` from `settings.skills` (immediate), then revoke grants. The image can be rolled back at any point. No Slack scope and no `ansible-infra` change is needed.

## 8. Acceptance criteria

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | `make mcp-secret-push` with a valid API key or client credentials stores a connection; the list shows its workspace and no secret | PRD-009 FR-1 |
| AC-2 | A pushed secret appears in no argument, output, table column or log; an invalid one stores nothing | PRD-009 NFR-1 |
| AC-3 | A mention containing a Linear credential gets a refusal and no model call is made | PRD-009 NFR-1 |
| AC-4 | (withdrawn) Only an owner bot's admin can grant | PRD-009 FR-3 |
| AC-5 | Update replaces the secret; after delete, every bot's next Linear request says there is no access | PRD-009 FR-2 |
| AC-6 | A bot with no grant is offered no Linear tool; after a grant it is, without a deploy | PRD-009 FR-10 |
| AC-7 | A user or channel outside the grant gets no Linear data | PRD-009 FR-5 |
| AC-8 | A grant without write, an API key connection or a connection without a write scope changes nothing in Linear | PRD-009 FR-6 |
| AC-9 | An allowed user asking about an issue gets its title, state and link | PRD-009 FR-7 |
| AC-10 | With a write grant, a requested issue is created or edited once, and the reply links it | PRD-009 FR-11 |
| AC-11 | After a channel or file was read, or another Linear connection, no Linear write runs | PRD-009 NFR-6 |
| AC-12 | Each executed call and each grant change has one audit row, and `make` is the only way to change a grant | PRD-009 FR-9, FR-10 |
| AC-13 | A `client_credentials` connection still works after its token expired, with no operator action | PRD-009 NFR-3 |
| AC-14 | With Linear unreachable, a Databricks question answers as before and a Linear one says it could not reach Linear | PRD-009 NFR-5 |

Release checklist (needs a person or another machine):

- [ ] A real API key and a real OAuth app (client credentials enabled) pushed against the Linear workspace (Linear workspace admin)
- [ ] The role in `SUPABASE_DB_URL` can create, update and delete Vault secrets on Supabase; only a stand-in `vault` schema was used so far (Supabase project admin)
- [ ] p95 added delay per call measured under PRD-009 NFR-4 (not recorded)

## 9. Risks and open questions

| Item | Type | Owner | Needed by |
|---|---|---|---|
| Is reaching all public teams acceptable for `client_credentials`, or should only restricted API keys be used? | open | hungnguyen | before release |
| Is the two-message limitation (section 6) acceptable? | open | hungnguyen | before release |
| Database statement logging could record Vault write parameters | risk | Supabase project admin | before rollout |
| Linear's write tools may not all be named `create_*` / `save_*` / `update_*`, or one may archive or trash; check the real list | risk | hungnguyen | before rollout |

## 10. Decision

- Status: Accepted
- Approved by: hungnguyen, 2026-12-24. No other reviewer is recorded; the Linear workspace admin, Supabase project admin and Slack app admin have not reviewed it. No cold read was done
- Deciders: hungnguyen
- Rationale: option A of section 5: tokens stay with us and every call passes our checks
- Dissent: none recorded
- PRD requirements updated: none by the decision. PRD-009 was `Approved` the same day. The two open questions of section 9 stay open, to be settled before release

## 11. Implementation notes

- 2026-12-23: built before this RFC was accepted, at hungnguyen's request, and revised to match (sections 1 and 4).
- Not built, although the text above says or implies it (found 2026-12-24):
  - There is no log line per Linear call (section 6, "Observability"); only failures are logged. The audit log records each call.
  - A new app token is not requested under a per-connection lock (section 4.4). A token obtained with a replaced secret is not cached (`secret_version`), but two requests may each ask for a token.
  - No list in the skill bounds the tool schemas (section 6, "Performance and capacity").
- The comparison in section 5 still mentions confirmation, NFR-2 and FR-3, FR-4, which were withdrawn before acceptance.
- 2026-12-24: the refusal of section 4.4 (AC-3) is built. Unlike section 4.7, the receiver changes too: it replaces a `lin_api_` or `lin_oauth_` value before queueing the mention, because job arguments sit in Redis and RQ logs them (NFR-1). It stays free of I/O. A client secret has no prefix and is not recognised. The same replacement runs on channel messages, thread replies and files the channel tools read, so a key left in Slack does not reach a model that way either.
- 2026-12-24: V32 indexes `mcp_audit_log` by bot, channel and thread.
- 2026-12-24: the write rule of section 4.2 is replaced. Linear names its tools `CreateIssue`, `ListIssues` and so on, so `create_*` / `save_*` / `update_*` matched nothing. The writes offered are now named one by one: `CreateIssue`, `UpdateIssue`, `PostComment`, `EditComment` (hungnguyen's choice: issues and comments), which also answers the last risk of section 9 and the PRD's open question on first-release actions. `PostComment` is refused on anything but an issue or a comment, so nothing is written to a GitHub pull request. `UpdateIssue` can change an issue's state, including to cancelled, and its team. The `sharedWith` and `delegate` arguments of both issue tools are removed from what the model is offered and refused when sent: they widen who sees an issue or start an agent on it.
- 2026-12-24: tool names were read from Linear's server. The read-only endpoint lists 58 tools and the full one 103 more. No write tool has been run against Linear.
- Checked against a stand-in MCP server, not against Linear.

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-23 | First draft. No cold read by a second reader yet | Requested by hungnguyen |
| 2026-12-23 | Credentials are managed with `make`, not Slack; OAuth becomes `client_credentials`; the callback route and modal are gone | hungnguyen's revision |
| 2026-12-23 | Grants by `make` instead of chat; writes without confirmation (section 11) | hungnguyen's revision |
| 2026-12-23 | Body rewritten to match the build; writing opt-in per grant; write safety from code review | Code review findings 1 to 9 |
| 2026-12-24 | Status Accepted; Decision filled; the open questions' needed-by moved to before release; implementation notes list what is not built | Approval by hungnguyen |
| 2026-12-24 | AC-6 traces to FR-10 (FR-4 is withdrawn); AC-3 built; V32 | Code review findings; hungnguyen's request |
| 2026-12-24 | Writes are an explicit list of four tools (section 11) | The assumed tool names did not exist; hungnguyen's choice |
