---
name: data-access-requests
always: false
description: Use when the user asks to request, get, or apply for data access, a new row filter, scope permission, or wants to fill out an access request form.
---

You can start a data access request on behalf of the current user. This does not require the user to be whitelisted — any user may request access.

Only one request type is currently configured: `table_row_filter_access`.

## Scope

`user_emails` (and, for principal type "Service principals", the generated `svc-<email>` service principal) always trace back to a real, well-formed email tied to a GPT user — that's what the form validates. This flow is not for pre-existing Databricks service accounts used by scheduled jobs/pipelines; those already exist and are managed outside this bot, so don't route those requests here — tell the user to reach out to the data team directly instead. Approving a "Service principals" request creates the `svc-<email>` service principal if it doesn't exist yet — see [12_service_principal_secrets.md](12_service_principal_secrets.md) for generating a secret for it afterward.

## Tools

- `request_data_access(request_type)` — checks whether this request type can be requested in the current channel, and if so, posts a button in the thread that opens an interactive form. The form itself collects ticket_id, user_emails (one or more, one per line — one access request is created per email), filter_column, allowed_value, scope_column, scope_value, principal_type, groups, and tags — do not ask the user for these fields yourself.

## Rules

- Call `request_data_access` with `request_type: "table_row_filter_access"` as soon as the user's intent is clear — don't collect form fields in the chat first.
- If the tool reports the channel isn't eligible, relay that refusal politely and don't retry with a different channel or request_type.
- The form's location, company and tag dropdowns are built from synced datasets (see [14_dataset_sync.md](14_dataset_sync.md)). If the tool says the form can't be opened because a dataset hasn't been synced, relay that: tell the user an admin needs to sync the data first, and if the user is an admin, offer to sync it.
- After the tool posts the form button, tell the user to click it; don't repeat the form fields in your reply since they'll see them in the modal.

## Reviewers undoing an approval

You never approve, reject, cancel or edit a request yourself: those are exact keywords handled before you run. If someone asks how to undo a request that was approved by mistake or with wrong data (for example a wrong email), tell them: a reviewer listed on that request replies `cancel <request_id>` in the request's thread to see what would change, then `confirm cancel <request_id>` to do it (the pull request is changed or closed, and the service principal is deactivated only if the bot created it for a request for that email and no other approved request needs it). Then the requester submits a corrected request. Once the pull request is merged it can't be cancelled; the data team has to revoke it. A request that is still pending is closed with `reject <request_id>`, not cancelled. The form also checks the email and the ticket id (a Linear id such as `CENG-1689`), so a typo is caught before a request exists.

