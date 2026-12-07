# RFC-<NNN>: <Short decision-oriented title>

<!-- One decision or one coherent change. Split at about 15 acceptance criteria. Replace a section you skip with "Not affected: <reason>". Do not leave a heading blank. -->

| | |
|---|---|
| Status | Draft / In review / Accepted / Rejected / Withdrawn / Implemented / Superseded by RFC-<n> |
| Authors | <names> |
| Reviewers | <owners of every affected system; security and operations when data handling, exposure or runtime behaviour change> |
| Created | <YYYY-MM-DD> |
| Review deadline | <YYYY-MM-DD> (silence is not approval) |
| Serves | <PRD-nnn FR-n, NFR-n, or "no PRD: <reason>"> |
| Depends on | <RFC-nnn, or none> |
| Supersedes | <RFC-nnn, or none> |
| Size | Mini (1-3 pages) / Standard / Large |

## 1. Summary

<!-- Three sentences: the problem, the proposal, the main trade-off. A reader who stops here should know what is being decided. -->

## 2. Context

<!-- What exists today, what is wrong or missing, constraints (technical, organisational, legal). Link the PRD. Facts only, no proposal. -->

## 3. Goals and non-goals

### Goals

- <outcome the design must achieve, with a number where one exists>

### Non-goals

- <plausible thing this design leaves out, and why>

## 4. Proposal

### 4.1 Overview

<!-- The design in one paragraph and, where it helps, one diagram. -->

### 4.2 Components and data flow

<!-- Each component and what it owns. How data moves, in order. -->

### 4.3 Interfaces and data model

<!-- API contracts, events, schemas, config. Enough that two teams could build against it independently. -->

### 4.4 Failure behaviour

<!-- For each main failure (dependency down, partial write, duplicate delivery, overload): what happens, what the user sees, how it recovers. -->

## 5. Alternatives considered

<!-- At least two real options. Include "do nothing" or "change less" where valid. -->

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: <chosen> | | | | Chosen: <reason> |
| B: <option> | | | | |
| C: <option> | | | | |

## 6. Cross-cutting concerns

| Concern | Impact and handling |
|---|---|
| Security | <threats, authn and authz, secrets, data exposure> |
| Privacy and compliance | <personal data, retention, regional rules> |
| Reliability | <availability target, single points of failure, degradation> |
| Observability | <logs, metrics, traces, alerts, dashboards, who is paged> |
| Performance and capacity | <expected load, growth, limits, load-test plan> |
| Cost | <run cost, one-off cost, how it scales> |
| Compatibility | <existing clients, data, APIs; deprecations> |

## 7. Migration and rollout

<!-- Steps in order, how each is verified, feature flags or staged exposure, the rollback step for each stage, and the point after which rollback is no longer possible. -->

## 8. Acceptance criteria

<!-- Observable from outside the code (behaviour at an interface, measurable result). Each traces to an FR or NFR. Do not restate coding standards. Never renumber once Accepted. -->

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | <given / when / then, or measurable result> | PRD-<nnn> FR-1 |
| AC-2 | | |

Release checklist (needs a person or another machine):

- [ ] <for example legal sign-off, production-like load test>

## 9. Risks and open questions

| Item | Type | Owner | Needed by |
|---|---|---|---|
| <text> | risk / open | <name> | <date> |

## 10. Decision

<!-- Filled when review closes. Keep dissent; do not delete reviewer objections. -->

- Outcome: <Accepted / Rejected / Withdrawn>
- Date: <YYYY-MM-DD>
- Approved by: <reviewers>, <YYYY-MM-DD>
- Deciders: <names>
- Rationale: <why this option>
- Dissent: <who objected and why, or none>
- PRD requirements updated: <ids, or none>

## 11. Implementation notes

<!-- Added after acceptance. Each deviation from this document, with the reason and date. A design change needs a new RFC that supersedes this one. -->

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
