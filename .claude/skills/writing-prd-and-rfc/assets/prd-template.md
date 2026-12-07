# PRD: <Product or feature name>

<!-- Fill in order. Delete guidance comments when done. List any section you skip under "Skipped sections" with the reason. -->

| | |
|---|---|
| Status | Draft / In review / Approved / Superseded |
| Owner | <name> |
| Reviewers | <engineering, design, QA, support, go-to-market, legal as needed> |
| Last updated | <YYYY-MM-DD> |
| Related | <PR/FAQ or proposal, the RFCs that satisfy this PRD (RFC-nnn), prior PRD> |

## 1. Overview

<!-- 3 to 6 sentences. The problem, who has it, evidence it is real, why now. No solution here. -->

## 2. Product type and size

- Type: <web app | mobile app | library or SDK | CLI | service or API | data pipeline | game>
- Size: <small | medium | large>
- Skipped sections: <section: reason; or "none">

## 3. Goals and non-goals

### Goals

<!-- Outcomes, not features. Each goal must be carried by at least one requirement below. -->

- G1: <outcome>
- G2: <outcome>

### Non-goals

<!-- Plausible things this product deliberately does not try to do. -->

- <non-goal and why>

## 4. Scope

| In this release | Out of this release |
|---|---|
| <capability> | <capability, and when or whether it is revisited> |

## 5. Users

<!-- One block per persona or user type. -->

- **<Persona>**: who they are, what they are trying to do, what blocks them today.

## 6. User journeys

<!-- Short numbered flows, one per main journey, from trigger to outcome. Include one failure path each. -->

1. <Journey name>: <trigger> → <steps> → <outcome>. Failure: <what the user sees when it goes wrong>.

## 7. Functional requirements

<!-- One behaviour per row. "Shall" statements the user or QA can check. Priority: Must / Should / Could / Won't (MoSCoW). Never renumber. -->

| ID | Requirement | Priority | Goal | Acceptance criteria |
|---|---|---|---|---|
| FR-1 | <what the system does, observable> | Must | G1 | <given / when / then> |
| FR-2 | | | | |

## 8. Non-functional requirements

<!-- Each as a number plus how it is measured. Cover what applies: performance, availability, security, privacy and compliance, accessibility, localisation, data retention, supportability. -->

| ID | Requirement | Target | How measured |
|---|---|---|---|
| NFR-1 | <attribute> | <number and unit, load condition> | <instrument and place> |

## 9. Success metrics

| Metric | Baseline | Target | By when | Source |
|---|---|---|---|---|
| <metric> | <value or "unknown: measuring is FR-n"> | <value> | <date> | <dashboard, query, survey> |

## 10. Dependencies, rollout and timeline

<!-- Teams and systems this depends on, launch approach (pilot, phased, flag), support and training needs, milestones. For a small product one line is enough. -->

## 11. Risks

| Risk | Likelihood | Impact | Mitigation | Owner |
|---|---|---|---|---|
| <risk> | L / M / H | L / M / H | <action> | <name> |

## 12. Decisions

<!-- One entry per decision: what, why, alternatives weighed. Later changes are checked against this list. -->

- D1: <decision>. Reason: <why>. Alternatives: <what else, why not>.

## 13. Open questions and assumptions

<!-- Every unresolved item and every guess. Tag each (open) or (assumption). Nothing here may appear above as if confirmed. -->

- (open) <question> - owner: <name>, needed by: <date>
- (assumption) <assumption> - confirm with: <name>

## 14. Revision log

| Date | Change | Findings or reason |
|---|---|---|
