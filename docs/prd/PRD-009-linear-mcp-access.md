# PRD: Linear access for bots through MCP, managed per bot

| | |
|---|---|
| Status | Draft |
| Owner | hungnguyen |
| Reviewers | Engineers of this repo, the Linear workspace admin, the Supabase project admin |
| Last updated | 2026-12-23 |
| Related | [RFC-012](../rfc/RFC-012-linear-mcp-access.md) |

## 1. Overview

The team runs several bots from one deployment. None of them can read or change anything in Linear, so people copy issue details between Slack and Linear by hand (assumption, not measured). Bots need Linear access, and each bot must get only the access an admin chose for it. Operators add and change credentials from the command line, and bot admins decide who may use them by chatting with the bot, without a deploy.

## 2. Product type and size

- Type: service or API (Slack bot)
- Size: medium
- Skipped sections: User journeys for error cases are inline in section 6.

## 3. Goals and non-goals

### Goals

- G1: A permitted user can read and change Linear items by asking a bot.
- G2: Each bot reaches only the Linear credentials and actions granted to it.
- G3: Operators manage Linear credentials with commands; bot admins grant and revoke access from Slack.
- G4: No Linear credential is readable in Slack, in a model input, in a log, or unencrypted at rest.

### Non-goals

- Other MCP servers. The design should not block them, but only Linear ships.
- Per-user Linear identity (each Slack user signing in as themselves).
- Linear webhooks, or the bot being assigned or mentioned inside Linear.
- Linear actions from scheduled (unattended) runs.

## 4. Scope

| In this release | Out of this release |
|---|---|
| Named Linear connections (API key or OAuth client credentials) | Other MCP servers |
| Per-bot grants: read or write, who, which channels | Per-user sign-in |
| Read and write actions, writes confirmed by the requester | Writes without confirmation |

## 5. Users

- **Operator**: has access to the project database. Adds, changes and removes credentials.
- **Bot admin** (`settings.admin_users`): decides which bots and people may use a connection.
- **Requester**: a Slack user a grant allows. Asks about or changes Linear items.

## 6. User journeys

1. Connect: operator runs the push command with a name and an owner bot → enters the secret at a hidden prompt → the command reports the Linear workspace. Failure: the command says why; nothing is stored.
2. Grant: admin asks to give a bot read or write on a connection → the bot confirms. Failure: an admin of a bot that does not own the connection is refused.
3. Use: a user asks about an issue → the bot answers from Linear. For a change, the bot posts what it will do → the user confirms → the bot does it. Failure: no grant means the bot says it has no Linear access here.

## 7. Functional requirements

| ID | Requirement | Priority | Goal | Acceptance criteria |
|---|---|---|---|---|
| FR-1 | An operator shall add a named Linear connection with one command, by API key or OAuth client credentials | Must | G3 | A valid secret → the connection is listed with its workspace; an invalid one stores nothing |
| FR-2 | An operator shall list, re-key and remove connections with commands | Must | G3 | Removing makes the next Linear request fail for every bot |
| FR-3 | Only admins of a connection's owner bot shall grant it to a bot | Must | G2 | Another bot's admin is refused |
| FR-4 | An owner admin shall grant and revoke a bot's access to a connection, with read or write level | Must | G2 | A bot with no grant has no Linear tools |
| FR-5 | A grant shall limit who may use it (admins, or everyone in listed channels) | Must | G2 | A user outside the grant is refused |
| FR-6 | What a bot can do shall be limited to the actions its Linear skill names and its grant allows | Must | G2 | An action outside either is never run |
| FR-7 | A permitted user shall read Linear items by asking the bot | Must | G1 | Answer names real issues with links |
| FR-8 | A permitted user shall create and change Linear items, after confirming the exact change | Must | G1 | Nothing changes before the confirmation |
| FR-9 | Every Linear action shall be recorded with who asked, where, which connection and the outcome | Should | G2 | One record per action |

## 8. Non-functional requirements

| ID | Requirement | Target | How measured |
|---|---|---|---|
| NFR-1 | Credential exposure | 0 occurrences of a credential in Slack replies, model inputs, logs, Redis or table rows in plain text | Tests; inspection during rollout |
| NFR-2 | Text read from Linear cannot cause a change by itself | 0 changes without a person's confirmation | Tests |
| NFR-3 | A connection keeps working without an admin re-authorising | 60 days with no use (assumption) | Staging observation |
| NFR-4 | Added delay per Linear call, excluding Linear's own time | p95 under 2 s (assumption) | Worker logs |
| NFR-5 | Linear being down does not break other features | Non-Linear requests behave as before | Tests |

## 9. Success metrics

| Metric | Baseline | Target | By when | Source |
|---|---|---|---|---|
| Linear actions run through bots per week | 0 | (open) | (open) | FR-9 records |

## 10. Dependencies, rollout and timeline

A Linear workspace admin to create the OAuth app. Ship read access first, then writes. No date set.

## 11. Risks

| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|
| A bot shows private Linear content to a channel that should not see it | M | H | Grants default to admins only; "everyone" needs a channel list | hungnguyen |
| Text in an issue steers the model | M | H | NFR-2 | hungnguyen |

## 12. Decisions

- D1: Credentials are added, changed and removed only with make commands (hungnguyen, 2026-12-23). Reason: a secret never passes Slack. Alternatives: paste into chat, or a Slack form (both rejected).
- D2: A connection has an owner bot, named when it is added. Reason: admin lists are per bot, so "any admin" would let one bot's admin take another's access. Alternatives: a global super-admin list (needs a new role).

## 13. Open questions and assumptions

- (open) Which Linear actions must the first release include? - owner: hungnguyen, needed by: before approval
- (open) Success target and date - owner: hungnguyen
- (open) Is confirming every change acceptable, or should some be automatic? - owner: hungnguyen
- (assumption) "Permitted" users default to bot admins only - confirm with: hungnguyen
- (assumption) People act in Linear as the app, not as themselves - confirm with: Linear workspace admin

## 14. Revision log

| Date | Change | Findings or reason |
|---|---|---|
| 2026-12-23 | First draft | Requested by hungnguyen |
| 2026-12-23 | G3, FR-1 to FR-3, D1: credentials are managed with commands, not in chat | hungnguyen's revision |
