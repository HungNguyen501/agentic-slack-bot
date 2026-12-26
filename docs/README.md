# Design documents

PRDs say what to build for whom and what done means; RFCs say how, and satisfy a PRD. The order is **PRD, then RFC**. How to write one, when one is required and how it is reviewed: [.claude/rules/planning-docs.md](../.claude/rules/planning-docs.md). Add a row here in the same change that adds a document.

```
docs/
  prd/PRD-<nnn>-<slug>.md   what and for whom (FR-, NFR- requirements, goals, metrics)
  rfc/RFC-<nnn>-<slug>.md   how (design, alternatives, AC- acceptance criteria that trace to the PRD)
```

Documents `001` to `006` describe features that were built before this workflow. Each PRD was written afterwards from the code and the old design document, and each old document was revised into an RFC that traces to it. Everything the code could not confirm is recorded in the PRD's "Open questions and assumptions" and in the RFC's "Risks and open questions", never as a measured fact. The old statuses `APPROVED` / `ADOPTED` became `Implemented`.

## Index

| # | Feature | PRD | RFC | FR / NFR / AC | RFC depends on |
|---|---|---|---|---|---|
| 001 | Scheduled reports: cron questions the bot asks itself | [PRD-001](prd/PRD-001-scheduled-reports.md) | [RFC-001](rfc/RFC-001-scheduled-reports.md) | 16 / 10 / 15 | none |
| 002 | Data access request form, review and approval PR; synced datasets that feed the form | [PRD-002](prd/PRD-002-data-access-request-form.md) | [RFC-002](rfc/RFC-002-data-access-request-form.md) | 37 / 18 / 39 | RFC-001 (scheduled dataset sync only) |
| 003 | Service principal secret generation and one-time view link | [PRD-003](prd/PRD-003-service-principal-secrets.md) | [RFC-003](rfc/RFC-003-service-principal-secrets.md) | 13 / 9 / 17 | none |
| 004 | PR review reminders: one-off check, recurring reminder, reactions | [PRD-004](prd/PRD-004-pr-review-reminders.md) | [RFC-004](rfc/RFC-004-pr-review-reminders.md) | 16 / 12 / 16 | RFC-001 |
| 005 | Characters: voices for PR reminders and agent replies | [PRD-005](prd/PRD-005-characters.md) | [RFC-005](rfc/RFC-005-characters.md) | 14 / 11 / 16 | RFC-004 |
| 006 | Channel analysis: reading a Slack channel and files, `analyze_channel` | [PRD-006](prd/PRD-006-channel-analysis.md) | [RFC-006](rfc/RFC-006-channel-analysis.md) | 18 / 12 / 17 | RFC-001 |
| 007 | Thinking animation: a per-bot emoji and on/off switch, changed by admins through the agent | [PRD-007](prd/PRD-007-thinking-animation.md) | [RFC-007](rfc/RFC-007-thinking-animation.md) | 10 / 6 / 15 | RFC-006 |
| 008 | Per-bot settings in one JSON column (replaces RFC-007's two columns; no new PRD, it protects PRD-007 FR-7, FR-8, NFR-2, NFR-4) | [PRD-007](prd/PRD-007-thinking-animation.md) | [RFC-008](rfc/RFC-008-bot-settings-json-column.md) | 0 new / 0 new / 8 | RFC-007 |
| 009 | Bot skills, admins and Slack app id move into the `settings` document; `enabled_skills` becomes `skills`, a list (every routed skill for existing bots) | [PRD-008](prd/PRD-008-bot-settings-consolidation.md) | [RFC-009](rfc/RFC-009-bot-settings-consolidation.md) | 14 / 6 / 15 | RFC-008 |
| 011 | Service principal credentials stored in a Databricks secret scope on approval; the reviewer-facing secret request and one-time link removed (`Accepted` 2026-12-16; supersedes RFC-003 and amends RFC-002's approval; not implemented yet) | [PRD-003](prd/PRD-003-service-principal-secrets.md) FR-7, FR-11 to FR-13; [PRD-002](prd/PRD-002-data-access-request-form.md) FR-34, FR-35 | [RFC-011](rfc/RFC-011-service-principal-credentials-scope.md) | 0 new / 0 new / 15 | RFC-002, RFC-010 |
| 010 | Cancelling an approved data access request: pull request change or close, service principal deactivation (amends RFC-002's "approved is final" and its revocation non-goal; RFC-002 stays in force) | [PRD-002](prd/PRD-002-data-access-request-form.md) G6, FR-26 to FR-32, NFR-17 | [RFC-010](rfc/RFC-010-data-access-request-cancel.md) | 7 / 4 / 17 | RFC-002 |
| 012 | Linear through MCP: connections and per-bot grants managed with `make`, reads, and edits by scope (`Accepted`; built in part, not tried against Linear) | [PRD-009](prd/PRD-009-linear-mcp-access.md) | [RFC-012](rfc/RFC-012-linear-mcp-access.md) | 8 / 5 / 13 | none |
| 013 | Comparing each data access request with its Linear ticket, under the requester's grant (`In review`; amends RFC-002; not released) | [PRD-002](prd/PRD-002-data-access-request-form.md) FR-38, FR-39, NFR-19 | [RFC-013](rfc/RFC-013-access-request-ticket-review.md) | 2 / 1 / 5 | RFC-002, RFC-012 |
| 014 | Incremental tests with Pants, reusing results a change cannot affect (`Accepted`; prototype only, CI not run) | [PRD-010](prd/PRD-010-incremental-build-test.md) | [RFC-014](rfc/RFC-014-incremental-build-test.md) | 7 / 4 / 10 | none |

PRD-001 to PRD-006 are marked `Approved` and RFC-001 to RFC-006 `Implemented`. These statuses are provisional until the pull request that adds the documents is reviewed and merged: that review is the approval the rules require ("Order and gates"), and the approvers are recorded as "not recorded" until then. PRD-007 is `Approved` and RFC-007 `Accepted` (hungnguyen, 2026-12-07); both were written after the code, and no other reviewer is recorded. RFC-008 is `Accepted` (hungnguyen, 2026-12-09) and supersedes RFC-007's storage decision only (two columns on `bots` become one `settings` JSON column), so RFC-007 is marked `Superseded by RFC-008` while the rest of it stays in force; RFC-008 is `Implemented` with V20 (2026-12-12), which drops the two old columns. PRD-008 is `Approved` and RFC-009 `Accepted` (hungnguyen, 2026-12-12); no other reviewer is recorded. RFC-009 is `Implemented` with V22 (2026-12-12), which drops the three compatibility columns; that migration is merged only after the image runs everywhere. PRD-002 was extended on 2026-12-13 (G6, FR-22 to FR-31, NFR-13 to NFR-16) and the additions are `Approved` (hungnguyen, 2026-12-13). FR-22 to FR-25 (stricter email and Linear-style ticket id checks, reviewer notes) are designed in section 4.5 of RFC-002 with AC-27 to AC-33, which is why the 002 row counts 31 / 16 / 33; FR-33 (a model review of each request against the existing rules, as a skill) is section 4.6 of RFC-002 with AC-34 to AC-36, added 2026-12-15 at hungnguyen's request (so the 002 row now counts 33 / 18 / 36); FR-26 to FR-31 (cancel) are RFC-010. PRD-003 and PRD-002 (FR-34, FR-35) were changed on 2026-12-16 at hungnguyen's request (the reviewer-facing secret request is shut down; an approval stores the secret in a Databricks scope); RFC-011 covers the change: it is `Accepted` (hungnguyen, 2026-12-16; no other reviewer recorded, no cold read) and RFC-003 is `Superseded by RFC-011`, but the code is not changed yet, so the 17 criteria of the 003 row still describe what runs today. Both were accepted by hungnguyen on 2026-12-13 and implemented the same day (V23 and the image are not released yet, and RFC-010's release checklist is open). Neither has had a cold read or a review by the data platform owner. PRD-009 is `Approved` and RFC-012 `Accepted` (hungnguyen, 2026-12-24); no other reviewer is recorded and no cold read was done. RFC-012 is not `Implemented`: it has not been tried against Linear and its release checklist is open. PRD-010 is `Approved` (hungnguyen, 2026-12-26; no other reviewer is recorded) and RFC-014 is `Accepted` (hungnguyen, 2026-12-26); it is not `Implemented`: CI has not run it. Next free numbers: **PRD-011**, **RFC-015**.

The PRDs and RFCs name code by the paths of the day they were written (`src/agent/…`, `src/<feature>/{core,infra,presentation}/`, `src/connectors/…`, `src/common/…`). The code has since moved to the layer-first layout ([layered-architecture.md](../.claude/rules/layered-architecture.md)): `<feature>/presentation/tools.py` is `api/<feature>.py`, `<feature>/core/service.py` is `service/<feature>`, the rest of `<feature>/core/` is `domain/<feature>/`, `<feature>/infra/` is in `infra/db/`, `infra/clients/`, `infra/cache/` or `infra/files/`, `connectors/` is `infra/clients/`, `common/` is `shared/`, and `agent/` is split the same way. The documents are not rewritten for it: it changes no behaviour and no stable contract.

Dataset sync has no document of its own: it is a capability of PRD-002 / RFC-002 (FR-17 to FR-21). A change to it that adds a decision gets its own PRD requirement and RFC (see the rules, "Changing an existing feature").

## Candidates to split later

Recorded in each RFC's Implementation notes, not done: RFC-002 (26 criteria; the synced-datasets part), RFC-004 (recurring reminders vs the one-off check), RFC-005 (cast management vs runtime voice), RFC-006 (phase 2, `analyze_channel`).

## Release checklist

Checks that need a person or another machine, and so are not acceptance criteria. Each RFC keeps its own under "Release checklist" in section 8 (all seven have items). Every item has an owner, or `not recorded` where the repo does not say. Add a line there, not here.

Other files: [workflow.jpg](workflow.jpg), the service diagram embedded in the root `README.md`.
