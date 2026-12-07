# Review checklists

Number every finding `P1`, `P2`, ... (use `R1`, `R2`, ... for RFCs) with impact High, Medium or Low. Cite the finding in each edit. An edit with no finding becomes an open question.

Ask the user before rewriting when a High finding can only be closed by them (budget, date, team, contradictory requirements). Put those questions in one batch.

## PRD checks

| Check | Fails when |
|---|---|
| Problem | The overview describes a feature, not a user problem |
| Goals | A goal has no requirement, or a requirement serves no goal |
| Testability | A requirement has no acceptance criteria, or uses "fast", "easy", "robust", "scalable" without a number |
| Solution leakage | A requirement names a technology, table, framework or architecture |
| Scope | There is no out-of-scope list, or a requirement appears in both columns |
| NFRs | Missing security, privacy, availability or performance for a product that clearly needs it, with no skipped-section reason |
| Metrics | A metric has no baseline, target, date or source |
| Contradictions | Two requirements cannot both hold (for example "no stored data" and "show history") |
| Feasibility | A requirement relies on a claim about a technology or existing system that was not verified |
| Honesty | A guess appears in goals, metrics, timeline or decisions without an **(assumption)** tag |
| Identity | IDs were renumbered, duplicated or deleted instead of marked withdrawn |

## RFC checks

| Check | Fails when |
|---|---|
| Traceability | The header names no requirement, or an acceptance criterion serves none |
| Coverage | A Must requirement the RFC claims to serve has no acceptance criterion |
| Decision | The summary does not say what is being decided |
| Alternatives | Fewer than two real options, or rejected options have no reason |
| Non-goals | None listed, or a non-goal is something the design actually does |
| Failure | Only the happy path is described |
| Cross-cutting | A heading is blank, or "none" has no reason |
| Rollout | No rollback step, or the irreversible point is not named |
| Criteria | A criterion mentions an internal function, or cannot be observed from outside; more than about 15 in one RFC |
| Dependencies | A dependency has a higher number than the RFC that needs it, or a dependency is not Implemented but this RFC is marked ready |
| Reviewers | An affected system's owner, or security or operations where required, has not seen it |
| Lifecycle | An Accepted RFC was edited in place instead of using implementation notes or a superseding RFC |
| PRD first | The RFC serves a PRD that is not Approved, or cites requirements the PRD does not define |

## Cold read

Give a reader only the PRD, the RFC and the RFCs it depends on. Ask: "What would you have to guess to implement this?" Accept at most five answers, most important first. Fix each as a clearer sentence or an open question with an owner. Record the result in the index or the revision log.

## Index checks (several RFCs)

- Every Must requirement appears in at least one RFC.
- Every RFC lists at least one requirement.
- Statuses match the RFC files.
- Release-checklist items have owners.
