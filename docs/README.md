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
| 002 | Data access request form, review and approval PR; synced datasets that feed the form | [PRD-002](prd/PRD-002-data-access-request-form.md) | [RFC-002](rfc/RFC-002-data-access-request-form.md) | 21 / 12 / 26 | RFC-001 (scheduled dataset sync only) |
| 003 | Service principal secret generation and one-time view link | [PRD-003](prd/PRD-003-service-principal-secrets.md) | [RFC-003](rfc/RFC-003-service-principal-secrets.md) | 10 / 9 / 17 | none |
| 004 | PR review reminders: one-off check, recurring reminder, reactions | [PRD-004](prd/PRD-004-pr-review-reminders.md) | [RFC-004](rfc/RFC-004-pr-review-reminders.md) | 16 / 12 / 16 | RFC-001 |
| 005 | Characters: voices for PR reminders and agent replies | [PRD-005](prd/PRD-005-characters.md) | [RFC-005](rfc/RFC-005-characters.md) | 14 / 11 / 16 | RFC-004 |
| 006 | Channel analysis: reading a Slack channel and files, `analyze_channel` | [PRD-006](prd/PRD-006-channel-analysis.md) | [RFC-006](rfc/RFC-006-channel-analysis.md) | 18 / 12 / 17 | RFC-001 |
| 007 | Thinking animation: a per-bot emoji and on/off switch, changed by admins through the agent | [PRD-007](prd/PRD-007-thinking-animation.md) | [RFC-007](rfc/RFC-007-thinking-animation.md) | 10 / 6 / 15 | RFC-006 |

PRD-001 to PRD-006 are marked `Approved` and RFC-001 to RFC-006 `Implemented`. These statuses are provisional until the pull request that adds the documents is reviewed and merged: that review is the approval the rules require ("Order and gates"), and the approvers are recorded as "not recorded" until then. PRD-007 is `Approved` and RFC-007 `Accepted` (hungnguyen, 2026-12-07); both were written after the code, and no other reviewer is recorded. Next free numbers: **PRD-008**, **RFC-008**.

Dataset sync has no document of its own: it is a capability of PRD-002 / RFC-002 (FR-17 to FR-21). A change to it that adds a decision gets its own PRD requirement and RFC (see the rules, "Changing an existing feature").

## Candidates to split later

Recorded in each RFC's Implementation notes, not done: RFC-002 (26 criteria; the synced-datasets part), RFC-004 (recurring reminders vs the one-off check), RFC-005 (cast management vs runtime voice), RFC-006 (phase 2, `analyze_channel`).

## Release checklist

Checks that need a person or another machine, and so are not acceptance criteria. Each RFC keeps its own under "Release checklist" in section 8 (all seven have items). Every item has an owner, or `not recorded` where the repo does not say. Add a line there, not here.

Other files: [workflow.jpg](workflow.jpg), the service diagram embedded in the root `README.md`.
