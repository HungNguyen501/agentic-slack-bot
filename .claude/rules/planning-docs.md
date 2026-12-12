# Planning Docs (PRD and RFC)

How a piece of work is planned before it is built. Method, templates and review checklists: the `writing-prd-and-rfc` skill in `.claude/skills/`. **This file wins over the skill's defaults** where they differ (file locations, numbering, which work needs a document). The index of every document is [docs/README.md](../../docs/README.md).

## PRD first, then RFC

The order is fixed: **PRD, then RFC**. The PRD says what to build for whom and what done means; the RFC says how, and must satisfy the PRD. Every RFC traces to PRD requirements, and every Must requirement is carried by an RFC. A decision record is not a separate file here: it is the RFC's "Decision" section. The gates between the stages are in "Order and gates" below.

| The change | Documents |
|---|---|
| A new feature, agent tool, flow, scheduled job kind, table, or a new external system (Slack scope, API, vendor) | A PRD, then an RFC for it. Both before the code |
| A change to what an existing feature does for its users (a new capability, a new limit, a changed permission, a changed invariant such as "Agent Loop Invariants", Redis keys, service boundaries) | A new `FR-` / `NFR-` in the feature's PRD (new number, never reuse), then the RFC change that satisfies it: a new section in the feature's RFC if it stays inside the design, a new RFC that supersedes it if it reverses a decision |
| A hard-to-reverse choice that does not change what users get: a table shape, a job path, a button `value` contract, a public URL | An RFC, even for a small change, and no new PRD. It names the requirement it protects (usually an NFR of the feature's PRD), or says `Serves: no PRD: <reason>` and states the problem and goals itself |
| A bug fix, a refactor with no behaviour change, a skill-text edit, a dependency bump, a constant tweak, a layer migration | None. The PR description is enough (a layer migration follows [layered-architecture.md](layered-architecture.md) "Existing code") |

The skill allows skipping the PRD for a small single-team change; this repo does not for a new feature, because a PRD is where the user, the problem and the measure of success get written down before design starts. Keep it as short as the feature (size "small": skip sections, list them in "Skipped sections"). Skip the RFC only when there is nothing to decide. A draft that is a step-by-step manual with no trade-offs is not an RFC.

## Order and gates

Each stage has a gate before the next starts (the skill's "Order and gates"):

| Stage | Gate to leave it |
|---|---|
| 1. Write the PRD (own PR) | The engineers who will build it have read it and raised their questions; the PR merges with `Status: Approved` |
| 2. Write the RFC against the approved PRD | Every PRD requirement it serves is cited, qualified with the PRD number; open questions have owners |
| 3. Review the RFC (own PR) | The review closes: `Accepted` or `Rejected`, with the "Decision" section filled |
| 4. Implement from the `Accepted` RFC | Each acceptance criterion shown to hold; the RFC becomes `Implemented` |

- An RFC is not `Accepted` until its PRD is `Approved`. Do not write an RFC against requirements nobody has agreed.
- A gap or contradiction found while writing the RFC goes back to the PRD as an `(open)` question for its owner. Do not edit requirements to fit the design; the RFC may go on with the point listed as an `(assumption)`.
- If the code shows a requirement cannot be met as written, stop and change the PRD first, then the RFC.

## Where they live and how they are named

- `docs/prd/PRD-<nnn>-<slug>.md` for a PRD and `docs/rfc/RFC-<nnn>-<slug>.md` for an RFC (three digits, lower-case kebab-case slug, as the skill's default layout), so a file sorts and is found by its number. The RFC that satisfies a PRD uses the same slug. An RFC for a decision shared by several PRDs, or one of several RFCs for one PRD, gets its own descriptive slug.
- IDs: `PRD-<nnn>` and `RFC-<nnn>`, numbered separately, next free number from [docs/README.md](../../docs/README.md), permanent and never reused (withdrawn and superseded documents keep theirs). Two branches can pick the same number: the later pull request renumbers before it merges. Requirements are `FR-<n>` / `NFR-<n>` and acceptance criteria `AC-<n>`, numbered inside their document and permanent too. Outside the document, cite them with the prefix (`PRD-003 FR-2`, `RFC-003 AC-4`).
- Copy the skill's templates (`.claude/skills/writing-prd-and-rfc/assets/`). In a PRD, delete a section that does not apply and list it under "Skipped sections". In an RFC, write "Not affected: <reason>". Do not leave a heading blank.
- Each RFC header names the PRD (`Serves: PRD-<nnn> FR-…, NFR-…`) and each PRD header lists its RFCs under "Related". Acceptance criteria rows cite the PRD too (`PRD-003 FR-2`), because requirement IDs are unique only inside one PRD. Both ways, in the same change.
- Every document is listed in [docs/README.md](../../docs/README.md) in the same change that adds it: status, dependencies, requirements covered.
- Links between documents are relative (`../prd/PRD-003-<slug>.md`). Paths in `docs/` are linked from `README.md`, `architecture.md` and code comments, so moving or renaming a file means fixing them.

## Fitting the repo

An RFC for this repo answers these in its Proposal, because reviewers will ask:

1. **Layer placement.** Which module in each layer (`api/<feature>.py`, `service/<feature>`, `domain/<feature>/`, `infra/db|clients|cache|files/…`), which ports, which composition root (`worker/wiring.py`, `receiver/wiring.py`, `scheduler/wiring.py`). New code follows [layered-architecture.md](layered-architecture.md).
2. **Service boundaries.** What the receiver, worker and scheduler each do. The receiver stays at "verify the signature and enqueue" unless the RFC asks for an exception and argues it (see [architecture.md](architecture.md) "Service Boundaries").
3. **Stable contracts.** Any change to an RQ job path, a Redis key pattern, the `access_form_options` / button `value` shape, or a migration, and the rollout order that keeps jobs already in the queue working.
4. **Data.** Tables and migrations (`src/infra/db/migrations/V<N>__`), with the `CLAUDE.md` "Data Models" entry the change must update.
5. **Agent surface.** New tool schemas (`AgentConfigs.TOOLS`), the `category`, who may call it (admin / channel / reviewer), whether it joins `ToolPolicy.READ_ONLY_TOOLS` or `UNTRUSTED_CONTENT_TOOLS`, and the agent skill file it needs.
6. **Configs and env vars.** Each new constant goes in its feature's `<Feature>Configs`; each new env var in `shared/configs.py`, `.env.example` and the `ansible-infra` repo (see CLAUDE.md "Deployment").
7. **Security and privacy.** Always filled in, never "not affected" without a reason: this bot holds Slack, Databricks, GitHub and OpenAI credentials and reads private channels.
8. **Rollout.** The order of migration, skills sync, image tag and Slack app scope changes, and the rollback step.

Acceptance criteria are observable behaviour at an interface (a Slack reply, a row, an HTTP response), not internal functions. The tests that cover them are written with the code, per [code-style.md](code-style.md) "Testing".

## Lifecycle

RFC statuses are the skill's: `Draft`, `In review`, `Accepted`, `Rejected`, `Withdrawn`, `Implemented`, `Superseded by RFC-<n>`. PRD statuses: `Draft`, `In review`, `Approved`, `Superseded`. Documents written before this rule used `APPROVED` and `ADOPTED`; they were moved to these words when the PRDs were written.

- **Review is the pull request.** The RFC is committed on a branch and opened as a PR, titled `docs: RFC-<n> <title>`, before any code for it. Reviewers: the person who owns each system the design touches, and whoever administers the Slack app, Databricks workspace or Supabase project when it changes what they run. Set a review deadline in the header. Silence is not approval.
- **Approved** (PRD) means the PRD's PR merged with `Status: Approved`, after the engineers who will build it have read it. **Accepted** (RFC) means the PR merged with `Status: Accepted`, the "Decision" section filled (including `Approved by`) and the PRD it serves already `Approved`. Code PRs for it link the RFC. The code may be in the same PR as the RFC only for a mini RFC.
- **Implemented** is set in the PR that finishes the work (or a follow-up), together with the index row.
- **After acceptance**, never rewrite it. A small deviation goes under "Implementation notes" with the reason. A design change gets a new RFC that supersedes the old one, and both link each other.
- When the code review of the implementation finds a design problem (as happened with `schedules.run_as` in channel analysis), record it in the RFC under "Implementation notes" or "Problems found", not only in the commit.

## Changing an existing feature

Each feature built before this rule now has a PRD and an RFC ([docs/README.md](../../docs/README.md) lists them). To change one:

- Start in the PRD: add the new requirement (new ID, with acceptance criteria and priority) or mark a dropped one `(withdrawn)`. Then change the RFC so it satisfies it, in the same PR as the code, so both keep describing what the code does ("Changes to Existing Code" and "Testing" included).
- A change that reverses a decision in the RFC gets a new RFC that supersedes it; both link each other and the PRD requirements are updated in the same change.
- Do not renumber, restructure or re-template a document as a side effect of an unrelated change. A retrofit is its own docs-only PR.

## Writing the PRD here

- Ground it in the existing code and docs first, and ask the requester only what they cannot tell (who the user is, the problem, how success is measured, hard constraints). Never fill a metric, baseline or target with a guess: write `(open)` or `(assumption)` with an owner.
- Users here are Slack users of the bot, split into the roles the code already has: any user, a bot admin (`bot.admin_users`), a channel-eligible requester, a reviewer. Name the role for every requirement.
- Product type is "service or API" (a Slack bot) unless it is a pipeline; size is usually small or medium.
- Non-functional requirements that nearly every feature here has to state with a number or an explicit "not affected": who may use it (authorisation), what private data it can expose, how long a job may run, what happens when Slack, Databricks, GitHub, OpenAI, Redis or Supabase is down, and cost per use where an LLM is called.
- Say what, not how. Tables, Redis keys, layers, ports and library choices belong to the RFC.

## Review

Before opening the pull request that adds a PRD or an RFC, run the PRD, RFC and index checks in the skill's `references/review-checklists.md`, number the findings and cite them in each edit. For an RFC about to be accepted, also do the cold read (list up to five things a reader with only the PRD and RFC would have to guess) and record the result in the revision log; if no clean-context reader is available, say so and apply the checklist yourself.

The `code-review` skill does not cover documents, so when reviewing a diff that adds an RFC or PRD, also check what most often fails: the RFC names an existing `Approved` PRD and every requirement it cites exists in it; dependencies have lower numbers; the index row exists and statuses match the files; the RFC names its layer placement and stable contracts; the alternatives section has at least two real options; the security section is filled in; every acceptance criterion traces to a requirement; every release-checklist item has an owner (write `not recorded` rather than inventing one).
