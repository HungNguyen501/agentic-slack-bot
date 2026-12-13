# RFC-010: Cancelling an approved data access request: pull request change or close, and service principal deactivation

*A reviewer undoes an approval before the pull request is merged, by two exact keywords, without cleaning up GitHub and Databricks by hand*

| | |
|---|---|
| Status | Implemented (2026-12-13; not released: the release checklist in section 8 is open) |
| Authors | hungnguyen |
| Reviewers | not recorded yet. Needed: the data platform owner (owns the governance repository and the Databricks identities this changes), the bot maintainers, and whoever owns security for the workspace (this adds a destructive action) |
| Created | 2026-12-13 |
| Review deadline | n/a (accepted on the day it was reviewed) |
| Serves | [PRD-002](../prd/PRD-002-data-access-request-form.md) G6, FR-26 to FR-32, NFR-13, NFR-14, NFR-15, NFR-17 (added 2026-12-13; all but FR-32 and NFR-17 `Approved` the same day, those two requested by hungnguyen in review) |
| Depends on | [RFC-002](RFC-002-data-access-request-form.md) (the request record, the review keywords, the approval flow, the pull request workflow it changes) |
| Supersedes | none. It amends RFC-002: the non-goal "Revoking access" is narrowed to "revoking after the merge", and `approved` stops being a final status (RFC-002 is not superseded; the amendment is recorded in its index row) |
| Size | Standard (15 acceptance criteria) |

## 1. Summary

An approval today cannot be undone: `approved` is final, and the approval has already created a Databricks service principal, added it to groups and opened a pull request. A reviewer who approved by mistake, or approved a request with wrong data (as on 2026-12-10, an email ending in `)`), can only fix it by hand in two systems. This RFC adds two exact keywords handled before the agent loop, `cancel <id>` (a preview that changes nothing) and `confirm cancel <id>` (does it): the request's rule is removed from its pull request, the pull request is closed (never merged) when it was the last one on it, and the service principal is deactivated (never deleted) when this approval created or reactivated it and no other approved request needs it. The main trade-off is that deactivation is reversible but leaves group memberships and any cached secret in place, and that a cancel is refused once the pull request is merged: revoking live access stays out of scope.

## 2. Context

Facts, from the code (paths are the layer-first ones of today):

- `service/access_control/review.py::handle_review_decision` refuses any decision on a request whose `status != 'pending'` ("already been approved and can't be changed"), then checks the request's own reviewer list. `_approve` calls `service_principals.find_or_create_service_principal` (create if missing, add to the requested groups), appends the rule with `data_platform_repo.open_data_access_pr` (branch `govern/<ticket>`, one pull request per ticket, check-then-create), then calls `update_access_request_status(... 'approved', pr_url=…)`.
- `find_or_create_service_principal` returns the SCIM resource only, so nothing records whether the principal was created by the approval. `find_service_principal_by_email` ignores `active`.
- `infra/clients/github.py` has no merge, close or branch-delete call. `list_approved_access_requests(ticket_id)` selects `status = 'approved'`, so a status other than `approved` drops a request out of the pull request text.
- `access_requests.status` is a Postgres enum `access_request_status` (`pending`, `approved`, `rejected`, V4).
- `reply_to_mention` runs `review.parse_review_command` first: only the first words `approve` and `reject` are recognised, and the rest of the text is searched for request ids.
- `service/service_principal_secrets` (PRD-003) looks the principal up by email and would also find an inactive one.
- The report that led here: on 2026-12-10 a request with the email `Jacob.Ray@vireohealth.com)` was approved; PR #287 and a service principal with that text existed; the thread could only say it "should be rejected and resubmitted". The input check that would have stopped it is [RFC-002](RFC-002-data-access-request-form.md) section 4.5; this RFC is for what remains when a wrong request is approved anyway, or was approved by mistake.

Need: PRD-002 G6, FR-26 to FR-31.

## 3. Goals and non-goals

### Goals

- A listed reviewer can see what a cancel will do, then do it, in the thread of the request (FR-26, FR-27).
- After a cancel, the pull request no longer carries the rule and is closed when it carries nothing else; the bot never merges (FR-28).
- A service principal this approval created or reactivated is deactivated unless something else needs it; one that was already there is never touched (FR-29).
- A cancel can be repeated after a failure and finishes (NFR-14). Only listed reviewers can do it (NFR-13). No model call, no secret in logs (NFR-15).

### Non-goals

- Cancelling after the pull request is merged (live access). The bot says the data team must revoke it.
- Editing a request or a pull request in place (PRD-002 D14).
- Deleting a service principal, removing its group memberships, revoking its cached secret (PRD-002 D11 and open question).
- Noticing a pull request closed on GitHub without the bot.
- Letting the requester, or any bot admin, cancel (PRD-002 D12).
- An agent tool. The agent cannot cancel; a skill note tells it the keywords exist (section 4.2).

## 4. Proposal

### 4.1 Overview

Two more review keywords, handled by `service/access_control/review.py` before the agent loop, exactly like `approve` and `reject`. A new module `service/access_control/cancel.py` holds the use case: `preview_cancel` and `confirm_cancel`. A pure planner in `domain/access_control/` decides, from the request, the other approved requests and the pull request's state, what a cancel would do, so the preview and the action cannot disagree. Every step is idempotent, the status becomes `cancelled` last, and the final transition is a compare-and-set.

### 4.2 Components and data flow

**Layer placement.**

| Layer | Module | What |
|---|---|---|
| `domain/access_control/` | `cancel_plan.py` (new, pure) | `plan_cancel(row, others_same_ticket, others_same_email, pr_state) -> CancelPlan \| Refusal`: which steps, and the reason a principal is kept. `CancelPlan` and `Refusal` are frozen dataclasses |
| `domain/access_control/` | `access_control_rules.py` | `remove_rules_entry(content, entry_text) -> str` (the inverse of the append: removes the exact text block, no other change; unchanged content when absent) |
| `domain/access_control/` | `configs.py` | `AccessControlConfigs`: the command words, the preview and refusal wording |
| `service/access_control/` | `cancel.py` (new) | The use case; calls `infra` modules directly, as `review.py` does |
| `service/access_control/` | `review.py` | `parse_review_command` also returns `cancel` / `confirm cancel`; `handle_review_decision` routes them; `_approve` records the provisioning flag and reactivates |
| `service/access_control/` | `service_principals.py` | `find_or_create_service_principal` returns a `ResolvedPrincipal(sp, provisioned)` (created, or reactivated); new `deactivate_service_principal` |
| `service/access_control/` | `data_platform_repo.py` | New `pull_request_state(pr_url)`, `remove_rule(ticket_id, entry_text)`, `refresh_pull_request(...)`, `close_pull_request_and_branch(ticket_id, pr_url)` |
| `infra/clients/github.py` | | New primitives `get_pull_request(number)` (state, merged), `close_pull_request(number)`, `delete_branch(branch)`. No merge primitive is added or may be |
| `infra/clients/databricks/scim.py` | | New `set_service_principal_active(sp_id, active)` (workspace SCIM PATCH `active`) |
| `infra/db/access_requests.py` | | New `list_approved_by_email(email, exclude_id)` (workspace-wide, case-insensitive), `mark_provisioned(id)`, `cancel_access_request(id, cancelled_by) -> bool` (compare-and-set on `status = 'approved'`) |
| `worker/tasks.py` | | Unchanged except the reply for several ids (wording says "one at a time"); the job path and the thinking placeholder stay |

**Service boundaries.** Receiver and scheduler are untouched. The work runs in the worker inside the existing mention job (`reply_to_mention`, up to 600 s, up to 3 RQ retries), so every step must tolerate a retry (section 4.4). No new RQ job, no new job path.

**Stable contracts.** RQ job paths, Redis keys, the button `value` and the options snapshot: unchanged. Slack scopes: none new. Env vars: none. New: migrations V23 and V24 (section 4.3).

**Agent surface.** No tool. The agent skill `11_data_access_requests.md` gets one paragraph: reviewers cancel an approved request with `cancel <id>` then `confirm cancel <id>` in its thread; the agent does not do it and never edits a request (this is what the reply of 2026-12-10 lacked). Skill edits reach every bot through `make skills-sync`, with no image.

**Parsing.** `parse_review_command` today claims any message that starts with `approve` or `reject`. `cancel` is a common word ("cancel my schedule"), and a schedule's id is also a UUID, so:

- `confirm cancel <id>` is claimed when the message starts with `confirm cancel` and holds an id.
- `cancel <id>` is claimed only when it holds an id, and when no request with that id exists in this thread the message falls through to the agent loop as it does today (the other keywords answer "no request found").
- A message that starts with `cancel` and holds no id is not claimed.

**Flow, `cancel <id>` (preview, changes nothing).**

1. Load the request scoped to this bot and thread (`get_access_request`). Absent: fall through (above).
2. `status` pending: "use `reject <id>`". `rejected` or `cancelled`: already closed. (Reported whoever asks, as the other keywords do.)
3. The replier must be in `row.reviewers` (NFR-13), else the same refusal as approve. The channel's category is not re-checked: a clean-up is never blocked by configuration (NFR-13).
4. Read the pull request's state from `row.pr_url`: `open`, `closed` (not merged) or `merged`. `merged`: refuse, say the data team must revoke it (unless the merged result does not hold the request's rule, implementation note 9 (f)).
5. Load the other approved requests on the same ticket and, for a service principal request, the other approved requests with the same email (any bot).
6. `plan_cancel` returns the plan; the reply names the pull request and what happens to it (rule removed and pull request closed, or rule removed and description refreshed, or already closed), the principal outcome with the reason (`will be deactivated`, `kept: it already existed`, `kept: request <id> also needs it`, `kept: approved before cancel existed, not recorded`), and the exact reply that confirms.

**Flow, `confirm cancel <id>`.** Steps 1 to 6 are repeated (state may have changed since the preview), and a missing request is answered "not found" (the confirm keyword is explicit). Then, in this order, each step safe to repeat:

1. **Remove the rule.** If the pull request is open: read `rules_v2.yaml` on `govern/<ticket>`, remove the exact text `format_rules_entry` produced for this request, commit `govern: <ticket> Remove row filter access rule for <email> (cancelled)`. If the text is not in the branch the step is treated as done (a retry).
2. **Deactivate the principal**, if planned: PATCH `active = false`. An already inactive principal is done.
3. **Close or refresh.** If no other approved request remains on the ticket: close the pull request without merging and delete the branch (so a later request for the ticket starts from the base branch: `ensure_branch` would otherwise reuse the old branch with its rule). Otherwise, for a service principal request regenerate and commit `service_principals.yaml` (it records `active`), and refresh the title and body with `build_pr` over the remaining approved requests. A pull request already closed unmerged skips this step's GitHub part.
4. **Mark cancelled**: `cancel_access_request(id, cancelled_by)` sets `status = 'cancelled'`, `cancelled_by`, `cancelled_at` where `status = 'approved'`; a false result (someone else cancelled meanwhile) is answered "already cancelled".

The reply lists what was done and, when a principal was kept, why. It links the pull request, or says it was closed.

**Approval changes (FR-29, FR-31).** In `_approve`, `find_or_create_service_principal` reactivates a principal that exists but is inactive (SCIM `active` false) before adding groups, and reports `provisioned = created or reactivated`. `_approve` writes `service_principal_provisioned = true` through `mark_provisioned` immediately after that call, before the pull request work: a retry after a failure finds the principal already there and would otherwise report `provisioned = false` and lose the fact that this request created it. The column is only ever set to true (`SET … = true`), never back.

### 4.3 Interfaces and data model

Migration `V23__access_requests_cancel.sql` (additive):

```sql
alter type access_request_status add value if not exists 'cancelled';

alter table public.access_requests
    add column if not exists service_principal_provisioned boolean not null default false,
    add column if not exists cancelled_by text,
    add column if not exists cancelled_at timestamp with time zone;
```

Migration `V24__access_requests_repo_settings.sql` (implementation notes 10 (e), 11 (b)): `add column if not exists repo_settings jsonb` on `access_requests`, the settings the approval used, and a backfill of the approved requests with the values fixed in the code before the settings came from the skill.

`ALTER TYPE … ADD VALUE` may not be used in the transaction that adds it; the migration only adds it. Existing rows get `service_principal_provisioned = false`, which means "unknown, never touched" (FR-29). `CLAUDE.md` "Data Models" (`access_requests`: status, the three columns) and `architecture.md` "Data Access Requests" (step 3 and a step 5, Cancel) change in the same pull request as the code; so does the `AccessRequest` row dataclass.

Command words and wording are `AccessControlConfigs` attributes. `list_approved_access_requests` already excludes `cancelled` (it selects `approved`), so a cancelled request leaves its ticket's pull request text on the next refresh.

### 4.4 Failure behaviour

"Same state" means the request stays `approved`. Confirming again continues, because each step checks before it acts.

| Failure | What happens | What the reviewer sees | Recovery |
|---|---|---|---|
| GitHub down or refusing at the state read (preview or confirm) | Nothing changes | "Sorry, something went wrong" (the existing review error reply) | Try again |
| GitHub fails during step 1 or 3 | Steps done stay done; same state | The error reply | Confirm again |
| Databricks fails at step 2 | The rule is already removed; same state | The error reply | Confirm again |
| Step 4 fails after 1 to 3 | Everything is undone in the world, the record still says approved | The error reply | Confirm again: steps 1 to 3 find nothing to do; step 4 completes |
| Pull request merged between preview and confirm, or before step 3 | Confirm refuses at the state read. If the merge happens after step 1 read it, the rule is already gone from the branch and the merge carries the rest; the principal step is skipped if not yet run | A refusal naming the merge | The data team revokes any live access by hand |
| The worker dies after the principal was created or reactivated | The approval recorded `provisioned = true` before the Databricks call, so the retry, which finds an active principal, keeps the record. Fails toward cleanup: if someone else created the principal between the failure and the retry, a later cancel could deactivate it; the cancel is an explicit reviewer action and the window is a failed approval's retry | The first approval's error or no reply | None needed |
| A request has no recorded service principal id (cannot happen for an approval made by this code) | The plan keeps the principal active and the preview and the confirmation both say there is nothing to deactivate | The "keep service principal … (no principal id is recorded …)" line | None needed |
| Two reviewers confirm at once | Steps are idempotent; only one `cancel_access_request` returns true | The second gets "already cancelled" | None needed |
| The mention job is retried by RQ after a failed reply | The same steps run again; no duplicate commit or pull request | The first reply, or "already cancelled" | None needed |
| The rule text is not in the branch because `format_rules_entry` changed since the approval | Treated as already removed; the pull request may still carry a rule | The reply links the pull request; the reviewer should look at the diff | Prevented by a test that pins `format_rules_entry` output (section 9) |
| Databricks accepts the deactivation but the principal had been deleted by someone | Not found: step 2 is done | The reply says the principal was not found | None |

### 4.5 Cost and operations

One GitHub state read, up to two commits and a pull request update or close, one SCIM PATCH, one SCIM listing for the snapshot: all in an existing job. No model call. INFO log per cancel: request id, the Slack user, which steps ran. No email, no secret.

## 5. Alternatives considered

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: exact keywords, preview then confirm, planner in `domain`, steps idempotent (this RFC) | Sections 4.1 to 4.4 | Predictable, testable, no model; the preview and the action share one planner | Reviewers must use the keywords; two messages | Chosen |
| B: the agent cancels from free text, with the GitHub MCP server and Databricks tools | A model decides what to edit and when | Natural phrasing; no new code for the edits | A destructive change decided by a model that reads requester-controlled text; free-form YAML edits to a large file; "never merges" becomes a prompt rule; breaks PRD-002 D2 and NFR-15 | Rejected (same reasons as RFC-002 alternative G) |
| C: one keyword, no preview | `cancel <id>` does it | One message | A mistaken approval is what we are undoing; a mistyped id acts at once | Rejected (PRD-002 D10) |
| D: a Slack button to confirm | Interactive message | Harder to mistype | The receiver would need a third handler exception and a new payload contract | Rejected: not needed for a two-keyword flow |
| E: edit the request and the pull request in place | Fix the email in the rule | Fewer steps for a typo | A changed email is a different principal and rule; many more failure cases | Rejected (PRD-002 D14); cancel and resubmit |
| F: delete the service principal | Full clean-up | Nothing left behind | Irreversible; secrets and group state to reason about | Rejected (PRD-002 D11): deactivate |
| G: deactivate and also remove its group memberships | Cleaner | No group access at all | Account-level membership calls, more failure cases, nothing to gain while inactive | Not chosen now; may be added if reactivation is not wanted to restore groups |
| H: do nothing, keep "reject and resubmit" | Status quo | No build | It does not work for an approved request (PRD-002 G6) | Not chosen |
| I: poll GitHub and deactivate principals of pull requests closed by hand | Catches drift | No keyword needed | A scheduled job, a source of surprise deactivations | Non-goal; revisit if drift happens |

## 6. Cross-cutting concerns

| Concern | Impact and handling |
|---|---|
| Security | A destructive action, so it is a deterministic command: only a reviewer listed on that request, looked up in that thread, after a preview. It runs before the agent loop, so no model, no tool and no channel text can trigger it. No merge primitive exists in the GitHub client, and an acceptance criterion pins that. A principal is deactivated only when this approval created or reactivated it and nothing else approved needs it; a request approved before this change is never touched. The reviewer list is the request's own copy (the existing gap, PRD-002 section 13, applies). Deactivated, not deleted: reversible. GitHub and Databricks credentials stay in the environment |
| Privacy and compliance | The preview and reply name the request id, the pull request and the principal's `svc-<email>` display name, which the thread already shows. `cancelled_by` stores a Slack user id. Records are kept (FR-30) |
| Reliability | Idempotent steps, the status last, one compare-and-set. A retry by RQ or by the reviewer finishes. A failure never leaves a principal deactivated while the pull request still grants it for long: the rule is removed first |
| Observability | One INFO log line per cancel and per refusal reason; warning when the rule text was not found. No new metric; the number of cancelled rows is a query (PRD-002 section 9) |
| Performance and capacity | A cancel is rare. A few HTTP calls, one SCIM listing (the snapshot), inside a 600 s job |
| Cost | No model call; a handful of API calls |
| Compatibility | Additive migration. Old code reads a `cancelled` row as "already cancelled" (`status != 'pending'`) and never lists it as approved. A deactivated principal found by `find_service_principal_by_email` is reactivated only by an approval (FR-31); `generate_service_principal_secret` (PRD-003) is not changed (open question) |

## 7. Migration and rollout

1. Apply V23 (the `db-migrate` workflow runs it on merge to `master`). Verify with `make db-migrate-info`. Rollback: nothing to undo; an enum value cannot be dropped and is harmless.
2. Release the image to the worker only (the receiver and scheduler are unchanged). Cancel works from the first mention job on the new image. Rollback: redeploy the previous tag; rows already `cancelled` stay readable as above.
3. `make skills-sync` for the `11_data_access_requests.md` note (merge to `master` does it). Rollback: revert the commit.
4. Verify in staging with a throwaway request: approve, `cancel`, `confirm cancel`, and check the pull request is closed, the branch gone and the principal inactive; then approve a new request for the same email and check it is active again (release checklist).

Point after which rollback is no longer simple: the first cancelled request. Rolling the image back past this RFC leaves such rows readable but with no way to act on them. Nothing is lost.

## 8. Acceptance criteria

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | Given an approved request and a listed reviewer, when `cancel <id>` is sent in its thread, then the reply names the pull request, says what would happen to it and to the service principal with the reason, and tells the reviewer to send `confirm cancel <id>`; the pull request, the principal and the record are unchanged. | PRD-002 FR-26 |
| AC-2 | Given a message `cancel <uuid>` where no request with that id exists in the thread (for example a schedule's id), or `cancel` with no id, then it reaches the agent as before and no request is touched. | PRD-002 FR-26 |
| AC-3 | Given `confirm cancel <id>` from a user who is not a listed reviewer, for a pending request, for a rejected or cancelled request, for an id from another thread, or for a request whose pull request is merged, then the reply says which case applies and nothing changes. A reply with no id or two ids gets the existing prompt. | PRD-002 FR-27, NFR-13 |
| AC-4 | Given the only approved request on a ticket is cancelled, then its pull request is closed unmerged and its branch is deleted, and a later request for the same ticket opens a new pull request that does not contain the old rule. | PRD-002 FR-28 |
| AC-5 | Given two approved requests share a ticket and one is cancelled, then the pull request stays open without the cancelled rule, and its title and description list only the remaining request. | PRD-002 FR-28 |
| AC-6 | Given the request's pull request was already closed unmerged, when the cancel is confirmed, then it succeeds and the remaining steps run. | PRD-002 FR-28 |
| AC-7 | Given an approval that created (or reactivated) `svc-<email>` and no other approved request names the email, when it is cancelled, then the principal exists and is inactive afterwards. | PRD-002 FR-29 |
| AC-8 | Given the principal existed active before the approval, or another approved request names the email, or the request was approved before V23, when it is cancelled, then the principal stays active and the reply says why. | PRD-002 FR-29 |
| AC-9 | Given a cancel completed, then the record shows `cancelled`, the confirming Slack user and the time, and `approve`, `reject` and `cancel` on it answer that it is already decided. | PRD-002 FR-30 |
| AC-10 | Given a deactivated principal and a new approved request for the same email, then the principal is active afterwards and in the requested groups. | PRD-002 FR-31 |
| AC-11 | Given an approval whose pull request step failed after the principal was created, and the reviewer approves again, then the record says the approval provisioned the principal (so a later cancel deactivates it). | PRD-002 FR-29 |
| AC-12 | Given the request type was disabled for the request's channel after approval, when a listed reviewer confirms a cancel, then it succeeds. | PRD-002 NFR-13 |
| AC-13 | Given GitHub or Databricks fails at any step of a confirmed cancel, then the reviewer gets the error reply and the request stays approved; confirming again finishes without a duplicate commit, pull request update or deactivation call, and ends `cancelled`. Two confirms at once end with one `cancelled` and one "already cancelled". | PRD-002 NFR-14 |
| AC-14 | Given any cancel, then the bot makes no merge request to GitHub (the client has no merge call), and no language model call is made. | PRD-002 FR-28, NFR-15 |
| AC-15 | Given a cancel, then the log lines hold the request id, the Slack user and the steps, and no email or credential. | PRD-002 NFR-15 |
| AC-16 | Given request A created `svc-<email>` and request B for the same email reused it, when A is cancelled the principal stays active and when B is cancelled afterwards it is inactive; given no request of the bot made it, then cancelling every request leaves it active (either order). | PRD-002 FR-32 |
| AC-17 | Given an approval or a cancel is running for a ticket or an email, when another approval or cancel for the same ticket or the same email is requested, then it answers that another decision is running and changes nothing; decisions on other tickets and emails are not held up. | PRD-002 NFR-17 |

Release checklist (needs a person or another machine):

- [ ] In staging, confirm that the workspace SCIM `PATCH` of `active` on a service principal works with the bot's token (this RFC assumes it; the existing group calls needed the account endpoint). Owner: not recorded.
- [ ] In staging, run section 7 step 4 end to end on a throwaway ticket. Owner: not recorded.
- [ ] Data platform owner confirms that deleting the `govern/<ticket>` branch of a closed pull request is acceptable on the governance repository. Owner: data platform owner.

## 9. Risks and open questions

| Item | Type | Owner | Needed by |
|---|---|---|---|
| `format_rules_entry` could change between an approval and its cancel, so the exact text is not found. Mitigation: a test that pins its output, and the reply links the pull request | risk | bot maintainers | before code review |
| A deactivated principal's cached secret (PRD-003) can still be handed out by `generate_service_principal_secret`. Should that tool refuse an inactive principal? (PRD-002 open question) | open | bot maintainers | before Accepted |
| A principal deactivated by someone else is reactivated by the next approval (FR-31) | open | data platform owner | before Accepted |
| Group memberships stay after a deactivation; reactivation restores them | accepted risk | data platform owner | n/a |
| Self-approval and the reviewer list being a copy at button time also apply to cancel | open (existing) | data platform owner | not set |
| A pull request closed on GitHub by hand never deactivates its principal | risk (non-goal) | data platform owner | not set |

## 10. Decision

Filled when the review closes.

- Outcome: Accepted
- Date: 2026-12-13
- Approved by: hungnguyen, 2026-12-13. No other reviewer is recorded: the data platform owner and security were not asked, and the open questions in section 9 and the release checklist in section 8 are still theirs to answer
- Deciders: hungnguyen
- Rationale: exact keywords with a preview and idempotent steps keep a destructive change deterministic and retry-safe; deactivation is reversible; the alternatives that put a model in the path (B) or edit in place (E) fail the PRD's decisions D2, D10 and D14 (section 5)
- Dissent: none recorded
- PRD requirements updated: none by this decision (PRD-002 G6, FR-26 to FR-31 and NFR-13 to NFR-15 were approved first)
- Cold read: not done, no clean-context reader was available; the review checklist was applied by the author

## 11. Implementation notes

Where the code differs from sections 4.2 and 4.3 (2026-12-13):

1. **Provisioning is recorded between two calls.** `find_or_create_service_principal(email)` returns a `ResolvedPrincipal(sp, provisioned)` and no longer adds groups; a separate `add_to_groups(sp, groups)` does. `_approve` calls `mark_provisioned` between them. With one call, a failure while adding groups would have lost the fact that the principal was created.
2. **A pull request closed by hand.** 4.2 said step 3 skips the GitHub part. The code deletes the leftover branch when no other approved request is on the ticket (`discard_branch(..., close_pull_request=False)`), because `ensure_branch` would otherwise reuse the old branch, with the rule, for a later request on the same ticket. It also makes a retry finish when the pull request was closed but the branch delete failed.
3. **`review.claims`.** `parse_review_command` cannot know whether a `cancel <id>` is about a request, so `worker/tasks.py` asks `review.claims(bot, thread_ts, decision, ids)` before starting the placeholder; a bare `cancel <id>` is claimed only when an id is an access request of the thread. `confirm cancel` is always claimed and `cancel` with no id is not a command.
4. **Smaller points.** `to_verified` moved from `review.py` to `service/access_control/verified.py` (both `review.py` and `cancel.py` need it, and `review.py` imports `cancel.py`). The GitHub primitives added are `get_pull_request`, `close_pull_request` and `delete_branch`; `data_platform_repo` gained `pull_request_state`, `remove_rule`, `refresh_pull_request` and `discard_branch`. The "several ids" prompt is one wording for every keyword. The skill note (`11_data_access_requests.md`) is in the same change.
5. **Not done here.** The release checklist (the SCIM `PATCH` of `active` against the real workspace, a staging run, the branch-delete agreement with the data platform owner) is open. AC-12 (a cancel does not depend on the channel still being enabled) holds because `cancel.py` never reads the category; no test asserts the absence of a call.
6. **Found by the automated review of the pull request (2026-12-13), fixed.** (a) Approvals append an entry only when its exact text is not in the file yet, so two requests can share one block and an entry the base branch already had was never appended; a cancel removed it anyway. The plan now has `rule_action` (`remove`, `keep`, `none`): the rule stays when another approved request on the ticket renders the identical entry or the base branch holds it (`data_platform_repo.rule_on_base_branch`), and the preview says so. (b) When a pull request closed by hand shares its ticket with other approved requests the branch stays, so the rule now comes off the retained branch whatever the pull request's state (a missing branch counts as removed: `github.try_get_file`). (c) A rule still in the file in another form (someone edited it) is no longer logged and skipped: `remove_rule` raises `RuleNotRemovableError`, which refuses the cancel with nothing else changed (the test for "still there" is rewritten in note 8 (a)). (d) The pull request's state is read again after the removal and before the principal is deactivated; a merge in between refuses the cancel. (e) The pull request's url must be in the repository the `data-platform-repo` skill names now (owner from `GithubConfigs`); otherwise the cancel is refused before any read, since the number would mean another pull request. (f) A 422 on deleting a branch counts as gone only after the branch is looked up and found missing.
7. **The three limitations of the same review, fixed at hungnguyen's request (2026-12-13; PRD-002 FR-32, NFR-17, D15).** (a) *Lock across workers.* `access_requests.decision_lock(ticket_id, email)` takes two non-blocking transaction-scoped advisory locks (`access_ticket:<ticket>`, `access_principal:<email>`, always in that order) on a connection whose transaction stays open for the block, the pattern of `DatasetRepository.lock`. `review.handle_review_decision` holds it around `_approve` and `cancel.confirm_cancel` around the check, the plan and every step, so a plan is never made from a ticket another worker is changing; a second decision is refused with "another approval or cancel ... is running" and changes nothing. The preview takes no lock (it changes nothing); `reject` takes it since note 8 (d). A block can last as long as its slowest calls (some HTTP calls of up to 30 s each); if Supabase closes an idle transaction first, the lock is lost and the block ends in an error on exit after its work is done, which the idempotent steps make safe to repeat. (b) *The provisioning marker* is now written before the change: `find_or_create_service_principal(email, before_change)` calls `mark_provisioned` just before it creates or reactivates the principal (and not when the principal is already active), so a failure after the change can no longer lose the fact. The cost is the other direction: a failed approval can leave the flag set although it never touched the principal, so the flag is read whatever the request's status is now (note 8 (b)). `ResolvedPrincipal` was removed; the function returns the SCIM resource. (c) *Ownership belongs to the principal.* A cancel deactivates the principal when no other approved request names the email and the bot created or reactivated it for this request or for any other request for that email (`access_requests.other_request_provisioned`, status not looked at since note 8 (b)), so cancelling the creator first and the reuser second ends with the principal inactive. A principal no request of the bot ever made is still never touched. One edge accepted: a principal someone reactivated by hand after a cancel is deactivated again when the last approved request for it is cancelled.
8. **Second automated review of the pull request (2026-12-13), fixed unless said.** (a) *"Still there" is about who explains a rule, not whether the YAML matches.* `rule_present` (a subset-of-keys match) refused a cancel for a rule the base branch or another request on the ticket legitimately had in another formatting, and passed a rule whose access value was edited. `access_control_rules.has_unexplained_rule(content, email, explained_texts)` replaces it: when the entry's text is not in the branch file, the cancel is refused only if the file holds a rule for that email that is not (compared as parsed YAML, email ignoring case) in the base branch's file or in an entry of another approved request on the ticket, or if a text cannot be read as YAML. `remove_rules_entry` removes a match only when it starts at a line start and no further line of the same list item follows (a key added by hand after the entry would otherwise leave an orphan line). `remove_rule` takes the other requests' entries. (b) *Ownership is read from every request.* `other_request_provisioned` no longer filters by status: the flag is written before the change, so a request whose approval failed afterwards may be the only record that the bot made the principal. Accepted cost: an approval that set the flag and then failed before the change also counts, so a principal that was never ours can be deactivated by a later cancel. (c) *The ticket's earlier requests follow the pull request.* After an approval opens or finds the pull request, `set_ticket_pr_url` points every approved request of the ticket at it, so a pull request closed by hand and replaced by a later approval does not leave the earlier requests naming the closed one. (d) *Everything that decides runs under the lock.* `handle_review_decision` reads the request once to know the lock keys (and refuses early a missing request, a decided or expired one and a non-reviewer, so those never take a lock), then re-reads and re-validates it inside `decision_lock` and only then rejects or approves; `reject` takes the lock too. A decision that finished while another waited is therefore seen. (e) *Fail before creating anything.* `_approve` reads the base branch's rules file before it touches Databricks (`base_rule_emails`, passed on to `pull_request_text`), so an unreachable repository or a wrong path fails the approval with nothing to clean up. `base_branch` follows git's ref rules (no empty or dot-leading component, no `.lock` suffix, no trailing dot) and a path has no empty or dot component. (f) *Ticket ids.* Only ASCII digits, at most nine, and the number loses its leading zeros (`CENG-0123` is `CENG-123`), so one ticket is one branch. (g) *The advisory lookups have a hard deadline.* `access_control_lookups` runs each on a thread and stops waiting after `NOTE_CHECK_TIMEOUT_SECONDS` in all, which covers the GitHub App token and installation requests the per-request timeout did not; the thread finishes on its own (each of its waits is bounded; the SCIM listing stops paging at its own deadline). (h) *Not changed, on purpose.* A pull request merged in the last moments between the second state read and the close is not prevented (GitHub has no compare-and-set for it), but it merges a branch the rule is already off, so nothing this cancel meant to take back is deployed; the order of the steps is explained in a comment in `cancel._confirm`.
9. **Third automated review of the pull request (2026-12-13).** Fixed: (a) `remove_rules_entry` skips blank and comment lines when it looks for a key added by hand after an entry. (b) *Ownership is of the principal, by id* (amends 8 (b)): `other_request_provisioned(email, exclude_id, service_principal_id)` counts a flagged request only when it recorded the same principal id, so a principal deleted and replaced by an administrator's is never deactivated because of the old one's request. To keep a failed approval counted, `_approve` records the id (`record_principal_id`) right after it created or reactivated the principal, not only when it ends; a failure between the change and that write, or before the change, leaves a principal active, never one that isn't ours deactivated. (c) *Merged pull requests keep their requests* (amends 8 (c)): `set_ticket_pr_url` is replaced by `replace_ticket_pr_urls`, which repoints only requests whose pull request `data_platform_repo.closed_pull_request_urls` found closed without merging, before the request is marked approved; requests of a merged pull request keep it, so a later pull request on the ticket can't hide the merge from their cancel. (d) *A request with no recorded pull request has no GitHub work*: the plan sets neither a branch deletion nor a rule removal (the preview said so; the code deleted the branch). (e) *A deleted principal is a done deactivation*: the SCIM PATCH's 404 is `ServicePrincipalNotFoundError` (domain), which `deactivate_service_principal` logs and returns on, so the rest of the cancel runs. (f) *An interrupted cancel can finish after the merge*: a merged pull request refuses the cancel only when the base branch holds the request's rule (`rule_on_base_branch`, now also true for the same rule in another formatting, and for a base file that can't be read); when it does not, the plan has no GitHub work, the principal is deactivated as usual and the request is marked cancelled. Cancel progress is inferred from the merged result, not stored. (g) *A changed `rules_path`*: `remove_rule` no longer reads "file missing on the ticket's branch" as removed when the branch exists (`github.branch_exists`); it refuses. Not done: the approval does not store the settings it used, so a change of the other settings of the `data-platform-repo` skill (`base_branch`, `service_principals_path`) while approved requests wait for their merge is not detected; change them only when none is waiting, or cancel those first.
10. **Fourth automated review of the pull request (2026-12-13).** Fixed: (a) *Every copy of the entry*: `remove_rules_entry` removes each whole-entry match, and `remove_rule` checks the text that would be written, not only the text it read, so an edited or duplicated copy that would stay on the branch refuses the cancel before anything is committed. (b) *Writes are against the version that was checked*: `github.update_file(..., expected_sha)`; the removal and the approval's append pass the sha they read, so a file someone edited in between is refused by GitHub (409) instead of overwritten (a retry reads again; the error reaches the reviewer like any GitHub failure). (c) *A retried approval keeps ownership only of the principal it made* (amends 9 (b)): when the retry did not create or reactivate the principal and the id recorded earlier is not the one it found (or none was recorded), `clear_provisioned` drops the flag before the approval records the found principal's id. (d) *Merged pull requests are read at their own commit* (amends 9 (f)): `rule_in_merged_pull_request` reads the rules file at the pull request's `merge_commit_sha` (`github.result_commit_sha`), not on the base branch the skill names now, so a rule edited after the merge or a changed `base_branch` can't pass for "the merge left the rule out"; no merge commit, or no rules file at it, counts as holding the rule. (e) *The approval's repository settings are stored* (migration V24, `access_requests.repo_settings jsonb`, null for earlier requests) and a cancel refuses, changing nothing, when the skill's settings differ (`CANCEL_SETTINGS_CHANGED`); this replaces the "not detected" limitation of 9 (g), and the branch-without-rules-file check of 9 (g) stays for requests approved before V24. A request approved before V24 has nothing to compare. (f) *`rule_emails` reads the YAML* (quoted keys, flow style) and a file that is not YAML makes the check unavailable (so the submission notes say "could not check" and an approval fails before it creates anything) instead of reading as nobody; it uses libyaml's parser when present. (g) *Advisory lookups* also turn a body that is not JSON, a content field that is not base64 and bytes that are not UTF-8 (`ValueError`, `KeyError`) into "could not check". (h) `_check` is split: `_locate_pull_request` returns the repository settings and the pull request's state, or the refusal.
11. **Fifth automated review of the pull request (2026-12-13).** Fixed: (a) *A merged rule edited before the merge still counts* (amends 10 (d)): the merged-result check is `has_rule_for_principal`, which looks for any rule with the request's email and principal at the merge commit whatever its other values, and treats an unreadable file as holding it; the full-rule comparison (`holds_rule`) stays only for "did the approval append anything" (`rule_on_base_branch`). Accepted cost: a rule for the same person and principal that was already live before the PR (different access) makes such a cancel refuse, and the data team revokes it. (b) *V24 backfills* approved requests with the values that were fixed in the code before the settings came from the skill (`vireox-data-platform`, `main`, the two paths of `18_data_platform_repo.md`), and a cancel of an approved request whose settings are null (approved by the old image between the migration and the rollout) is refused, saying to take the rule off by hand (amends 10 (e)). (c) *Closed is not final*: the plan takes the rule off the branch whatever the pull request's state, and the second state read runs for every recorded pull request that was not merged at the first read, so a pull request closed by hand, reopened and merged during the cancel stops it before the principal is deactivated. (d) *A changed base branch with an open pull request*: `check_open_pull_request` refuses (before a principal is created, and again before any write) when the ticket's open pull request targets another base than the skill names (`find_open_pull_request` now returns its base). (e) *YAML safety*: `_load` refuses aliases (a rules file has no use for them; a recursive or fanning-out one made every walk loop) and text nested deeper than `RULES_MAX_NESTING`, because libyaml's parser crashed the process on a document nested tens of thousands of levels deep (found by the new test); the walk over the parsed document is iterative. A file refused this way reads as "could not check" for the notes and as "cannot be verified" for the cancel checks. Not changed: *ticket ids of requests stored before this change* keep their literal ids, so `ceng-0123` and a new `CENG-123` are different tickets (different branch, lock and pull request), exactly as `ceng-123` and `CENG-123` always were; changing stored ids would point their cancel at another branch, and Linear numbers carry no leading zeros, so the difference exists only for typing mistakes.
12. **Sixth automated review of the pull request (2026-12-13).** Fixed: (a) *The order of the last steps*: rule off the branch (or checked), then the pull request closed or refreshed, then its state read again, then the principal deactivated. Closing before the read leaves no merge window for a pull request the cancel closes, including one whose rule stays because the base branch has it (amends the order of 10/11 (c)). (b) *A kept rule is checked, not skipped*: when the rule stays (shared with another request, or already on the base branch) `check_retained_rules` runs the same "unexplained rule for this person" test as a removal, so an edited rule can't stay in the pull request behind a cancel that reports success. (c) *One ticket, one set of settings*: an approval is refused before anything is created when an earlier approved request on the ticket recorded other settings (or none) than the skill names now, unless that request's pull request is merged (read under the settings it was approved with, `request_pull_request_merged`); this also covers replacing a closed pull request after a settings change, which would otherwise repoint requests that then refuse to cancel. (d) *`_load` turns the constructors' `ValueError` / `OverflowError`* (a date such as `2026-13-01`) into the same unreadable-file result as a YAML error. (e) `_approve` is split into `_preflight` (everything that can refuse), `_resolve_principal` and `_publish`, so the order "refuse before touching the principal" is in the code's shape. (f) *Reactivated principals keep their groups*: a cancel deactivates a principal and leaves its memberships (PRD-002 FR-29), so a later approval that reactivates it brings the earlier groups back. The bot does not remove them (it can't tell which an administrator manages by hand, and SCIM member removal is not verified against the real workspace); the approval's reply instead names the groups the principal still has that this request did not ask for (`APPROVE_REACTIVATED_GROUPS`), for the reviewer to remove. Open for the release checklist: whether to record the bot's own memberships and remove them on cancel.

13. **Seventh automated review of the pull request (2026-12-13).** Fixed: (a) *The depth guard counts parser events* (amends 12): `_load` counts the nesting of collections on `yaml.parse` events, which take no stack however deep the text goes, and refuses an alias or a depth over `RULES_MAX_NESTING` before the loader is built. The character count of brackets and indentation is gone: it missed `- - - value` and counted brackets inside quoted scalars. (b) *One file for both paths*: `parse_repo_settings` refuses a skill whose `rules_path` and `service_principals_path` are the same file, since the second write of a service-principal approval would replace the rule the first appended. (c) *A merge after the rule came off the branch*: the last read of a pull request that was not merged when read first, when it now says merged, refuses only if `rule_in_merged_pull_request` finds the rule in what was merged; a merge of a branch the rule was already off deployed nothing of it and the cancel finishes. (d) *Requests of the pull request, not of the ticket*: `_pull_request_mates` is the other approved requests with the same `pr_url`; the plan (close or refresh), the kept-rule check, the retained-rule check and the refreshed text use it, so an earlier request of the ticket whose pull request merged no longer keeps an emptied pull request open (its rule is on the base branch, which `rule_on_base_branch` already accounts for). (e) *The snapshot is refreshed after the deactivation*: a pull request that stays open for others is refreshed (title, body and `service_principals.yaml`) after the principal is deactivated and only if it is still open, so the committed snapshot shows `active: false`; closing a last pull request stays before the state read. A refresh that fails after the deactivation leaves the request approved and confirming again repeats it. A pull request that merged between the read and the refresh carries the earlier snapshot, which no later step can correct. (f) *A retained branch on another base*: with no open pull request, an approval refuses when the ticket's branch still exists and an earlier request of the ticket was approved against another base branch than the skill names now (`APPROVE_BRANCH_BASE_CHANGED`); the branch is reused as it is, not rebased, so the new pull request would carry that base's commits. The reply says to delete the branch or use another ticket id. (g) *An unknown principal id is not a replacement*: `_record_ownership` keeps the flag and records the id when the earlier attempt marked the request and never recorded one (the write of its id is what failed); it drops the flag only when a recorded id differs. Leaving a principal the bot made active after a cancel is worse than deactivating one an administrator made in the meantime, which a reactivation undoes; refusing the approval was not chosen since nothing in the bot could reconcile it. (h) *The groups warning on the retry*: it is given whenever the approval owns the principal, including the retry that finds it already active. (i) `_ticket_refusal` and `_resolve_service_principal` / `_record_ownership` split `_preflight` and `_resolve_principal`; the order (all checks before the first write) is unchanged.

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-13 | Accepted by hungnguyen; decision filled in. Cold read not done (no clean-context reader) |
| 2026-12-13 | First draft | PRD-002 G6 and FR-26 to FR-31, from the request of 2026-12-10 and the decisions of 2026-12-13 (reviewers only, deactivate, ticket id checked for format only) |
| 2026-12-13 | Implemented; implementation notes added; status `Implemented` | Code for PRD-002 FR-26 to FR-31, NFR-13 to NFR-15 |
| 2026-12-13 | Found by the automated review of the pull request: implementation note 6 (six fixes); note 7 (three known limitations) added | Review of the pull request |
| 2026-12-13 | The three limitations of note 7 fixed: note 7 rewritten, AC-16 and AC-17 added, failure table row changed; header now serves FR-32 and NFR-17 | Requested by hungnguyen; PRD-002 FR-32, NFR-17 and D15 added first |
| 2026-12-13 | Second review of the pull request: implementation note 8 (rule explained by base or other requests, ownership from every status, ticket pull request urls kept in step, decisions under the lock, early read of the base branch, ref and ticket id validation, hard lookup deadline); notes 6 (c) and 7 amended | Review of the pull request |
| 2026-12-13 | Third review of the pull request: implementation note 9 (blank and comment lines after an entry, ownership by principal id, merged pull requests keep their requests, no GitHub work without a recorded pull request, deleted principal tolerated, a cancel interrupted before a merge can finish, a changed rules path refused); notes 8 (b) and 8 (c) amended | Review of the pull request |
| 2026-12-13 | Fourth review of the pull request: implementation note 10 (all copies of an entry, writes against the checked sha, ownership kept only for the principal a retry made, merged result read at its merge commit, repository settings stored with the approval (V24) and compared at cancel, rules emails read as YAML, decode failures in the lookups); notes 9 (b), 9 (f) and 9 (g) amended | Review of the pull request |
| 2026-12-13 | Fifth review of the pull request: implementation note 11 (merged result judged by person and principal, V24 backfill and refusal of unrecorded settings, closed pull requests lose the rule and are re-read, base branch of an open pull request checked, YAML aliases and depth refused); notes 10 (d) and 10 (e) amended; legacy ticket ids left as they are | Review of the pull request |
| 2026-12-13 | Sixth review of the pull request: implementation note 12 (close before the last state read, kept rules checked, one set of settings per ticket, constructor errors in `_load`, `_approve` split, reactivated principals' groups reported); the release checklist gains the group question | Review of the pull request |
| 2026-12-13 | Implementation note 13 (seventh review of the pull request) added | Review of the pull request |
