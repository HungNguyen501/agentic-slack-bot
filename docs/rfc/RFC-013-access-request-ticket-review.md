# RFC-013: Each data access request is compared with its Linear ticket, under the requester's own grant

| | |
|---|---|
| Status | In review (the code is in the same change; not released, not tried against Linear) |
| Authors | hung@100xteam.ai |
| Reviewers | (open): engineers of this repo, data platform owner, Linear workspace admin |
| Created | 2026-12-24 |
| Review deadline | (open) |
| Serves | [PRD-002](../prd/PRD-002-data-access-request-form.md) FR-38, FR-39, NFR-19, D19 |
| Depends on | [RFC-002](RFC-002-data-access-request-form.md) (the submission and its notes), [RFC-012](RFC-012-linear-mcp-access.md) (connections, grants, audit) |
| Supersedes | none. Amends RFC-002: its alternative L (check the ticket in Linear) is now chosen |
| Size | Small |

## 1. Summary

The form already asks for a Linear ticket id. When a request is submitted, the worker reads that ticket and tells the reviewer, in the review message, whether the request matches it. The ticket is read only if a Linear grant of the bot admits the requester in that channel. A separate model call compares the two and may answer only with fixed codes, so no ticket text reaches Slack.

## 2. Context

The reviewer had to open the ticket by hand to check that it asks for the access on the form (assumption, not measured). RFC-012 gave bots Linear connections and per-bot grants. The difficulty is that anyone who can open the form can type any ticket id, and the review message is posted where they can read it.

## 3. Goals and non-goals

- The reviewer sees a link to the ticket and what differs from it.
- A requester learns nothing from a ticket they could not have asked the bot about, and never reads its text.
- Non-goals: blocking or deciding an approval; writing to Linear; reading comments or attachments; summarising the ticket.

## 4. Proposal

**Flow**, in `submit_data_access_request`, after the existing notes and within the same 70 s deadline:

1. `service/mcp/tools.read_issue` picks the bot's grants that admit the requester in the channel (the rule of the `linear__*` tools, `domain.mcp.policy.admits`) and reads the ticket typed on the form with Linear's `RetrieveEntities` MCP tool on the read-only endpoint. Each read is written to `mcp_audit_log`.
2. Read the `access-request-review` skill (RFC-002 4.6): the `ticket-instructions` block above its first `---` line. The review of RFC-002 4.6 is given only the text under the line, so the image already running does not see the block.
3. One model call (`Configs.REVIEW_MODEL`, no tools, 30 s, no retry) gets the title, description and status (Linear keys replaced, 6000 characters each) and the form's fields, and returns `{"reviews": [{"user_email", "mismatches": [code]}]}`.
4. Code turns the codes into fixed sentences (`AccessControlConfigs.TICKET_MISMATCHES`). The link is cut after the identifier, because Linear's URL may end with the title. A deleted ticket reads as not found, and a text over the limit is marked `[cut]`. A closed ticket is one of the codes, judged from the status name.

**What the reviewer sees**: above the requests, the link (or why the ticket was not read); under each request, its mismatches or "no mismatch"; a request the answer does not cover properly also says it could not check. When the whole comparison failed, only the header says so. A bot with no Linear grant shows nothing.

**Layer placement.** `domain/access_control/ticket_review.py` (pure: model input, answer parsing, lines); `domain/mcp/linear/policy.issue_of`; `service/access_control/ticket_review.py` (orchestration); `service/mcp/tools.py` (`read_issue`). No `api`, wiring or receiver change.

**Stable contracts.** No job path, Redis key, button value, table or migration changes. No new env var or Slack scope. The agent gets no new tool.

**Failure behaviour.** Any failure (skill, grants, Linear, model, deadline) is one "could not check" line. The submission is recorded and posted as before.

**Rollout.** Skills sync (on merge), then the worker image. The bot needs a grant that covers the review channel (`make mcp-grant`, `MCP_CHANNELS` for people who are not bot admins). Rollback: revoke the grant, or redeploy the previous image.

## 5. Alternatives considered

| Option | Why not |
|---|---|
| Give the ticket to the existing review call (RFC-002 4.6) and ask it not to quote it | Its notes are free text, so only an instruction would keep ticket text out of the channel, and the ticket could steer the other findings |
| A list of allowed Linear teams | A team key to keep up to date; dropped at hungnguyen's request |
| Any grant of the bot is enough, whoever asks | A requester could learn about tickets they may not ask the bot about |
| A dedicated connection setting for the review | One more thing to configure; grants already say who may read what |
| Let the review model call the Linear tools | Unbounded reads for an advisory note |
| Summarise the ticket in the thread | Puts private ticket text in a channel |
| Do nothing | The reviewer keeps opening each ticket |

## 6. Cross-cutting concerns

| Concern | Handling |
|---|---|
| Security | Grant of the requester, fixed answer codes, no tools. What still leaks to someone who passes the grant: whether any ticket the connection sees exists or is closed, and which of the codes apply, so repeated submissions can probe a ticket's company or locations; each leaves a request record and an audit row |
| Prompt injection | Anyone who can edit the ticket can steer the codes (for example to "no mismatch"). The note is advisory and the link is shown |
| Privacy | The ticket's title, description and state go to OpenAI. Nothing of them is stored or logged |
| Cost and time | One more model call per submission; bounded by the existing deadline, and it runs last, so slow earlier lookups can leave it "could not check" |
| Reliability | Linear is only touched for a bot with an admitting grant |

## 7. Migration and rollout

None beyond section 4.

## 8. Acceptance criteria

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | A submission by an admitted requester shows a link and, per request, the mismatches or "no mismatch" | PRD-002 FR-38 |
| AC-2 | A requester no grant admits, gets "was not read" and no model sees the ticket | PRD-002 FR-39 |
| AC-3 | No text of the ticket (title, description, state name, URL slug) appears in the review message | PRD-002 NFR-19 |
| AC-4 | With Linear, the model or the skill unavailable the summary is still posted with "could not check", and approve works | PRD-002 FR-38 |
| AC-5 | A bot with no Linear grant posts the same summary as before, except that "could not check the Linear ticket" can appear when its grants can't be read in time | PRD-002 FR-38 |

## 9. Risks and open questions

| Item | Owner |
|---|---|
| The answer's shape was checked through a claude.ai Linear connector, not through the bot's own read-only endpoint | hungnguyen, before release |
| Whether comments should be read later | data platform owner |

## 10. Decision

Pending review.

## 11. Implementation notes

None yet.

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-24 | The ticket is read with the MCP tool instead of a GraphQL query of its own | hungnguyen asked to use the Linear MCP |
| 2026-12-24 | Team list removed | hungnguyen: no hard-coded team, read the ticket typed on the form |
| 2026-12-24 | First version, with the code | hungnguyen asked to use the form's ticket as context for the review, and chose the grant, team, content and display rules above. No cold read |
