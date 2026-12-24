"""Persisting a submitted data access request form and posting it back into the thread for review."""
import logging
import time
from dataclasses import asdict, dataclass
from typing import NamedTuple

from domain.access_control.access_control_rules import rule_entries
from domain.access_control.access_request_submission import VerifiedAccessRequest
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.emails import parse_emails, service_principal_name
from domain.access_control.errors import CheckUnavailableError, RepoSettingsError
from domain.access_control.repo_settings import parse_repo_settings
from domain.access_control.request_review import remaining_budget
from domain.access_control.ticket_ids import normalise_ticket_id
from domain.access_control.ticket_review import TicketReview
from domain.bots.models import BotConfig
from infra.cache.chat_history import record_thread_messages
from infra.clients import access_control_lookups, slack
from infra.db.access_request_categories import channel_authorized, get_access_request_category
from infra.db.access_requests import AccessRequest, add_access_request
from service.access_control import principals
from service.access_control.request_review import review_requests
from service.access_control.ticket_review import review_ticket

log = logging.getLogger("service.access_control.submission")


class _Lookups(NamedTuple):
    """What the advisory notes of one submission read from outside; None for a lookup that could not be made."""

    rules: list[dict] | None
    workspace_groups: set[str] | None
    reviews: dict[str, list[str]] | None


@dataclass(frozen=True)
class _Batch:
    """What the requests of one submission share: where it was posted, the form's fields and the lookups made once for all its emails."""

    bot: BotConfig
    request_type: str
    channel: str
    thread_ts: str
    requester_id: str | None
    reviewers: list[str]
    fields: dict
    ticket_id: str
    principal_type: str
    found: dict[str, dict]
    lookups: _Lookups
    total: int
    ticket: TicketReview


def _record_request(batch: _Batch, index: int, user_email: str) -> str:
    """Persist the request for one email, then render its review section (the row exists before anything about it is shown)."""
    found = batch.found.get(user_email)
    display_name, principal, principal_missing = _resolve_principal(user_email, batch.principal_type, found)
    verified = _to_verified(batch.fields, batch.ticket_id, batch.principal_type, user_email, display_name, principal)
    row = add_access_request(
        bot_id=batch.bot.bot_id,
        request_type=batch.request_type,
        channel=batch.channel,
        thread_ts=batch.thread_ts,
        requester_id=batch.requester_id,
        reviewers=batch.reviewers,
        **asdict(verified),
    )
    notes = [*_request_notes(verified, found, batch.lookups), *batch.ticket.notes.get(user_email, [])]
    return _review_section(batch.bot.bot_id, index, batch.total, row, verified, principal_missing, notes)


def submit_data_access_request(
    bot: BotConfig,
    channel: str,
    thread_ts: str,
    requester_id: str | None,
    request_type: str,
    reviewers: list[str],
    fields: dict,
) -> str:
    """Persist a submitted data access request form and post it back into the requesting thread for review.

    The form's user_emails field can hold multiple comma/newline-separated addresses; this
    fans out into one independent access_requests row per email (sharing the rest of the
    form's fields), each with its own id — reviewers approve/reject them individually via the
    same "approve <id>" mechanism used for any single request.

    Args:
        bot: Per-bot config (bot_id scopes the Supabase rows, bot_token posts to Slack).
        channel: Slack channel ID the original request thread lives in.
        thread_ts: Timestamp of the thread to post the review request into.
        requester_id: Slack user ID who submitted the form.
        request_type: The access request category that was submitted.
        reviewers: Slack user IDs to notify for review.
        fields: Flattened {block_id: value} dict extracted from the modal's view.state.values.

    Returns:
        The Slack message timestamp (ts) of the last posted review-request chunk.
    """
    emails = parse_emails(fields.get("user_emails") or "")
    # Deliberately not logging `fields`: it carries the requested emails and access scope.
    log.info("Data access request submitted: request_type=%s requester_id=%s recipients=%d", request_type, requester_id, len(emails))

    # Re-validate against access_request_categories rather than trusting the button's
    # baked-in snapshot from when the form was first offered — the category or this
    # channel's entry in it may have been revoked in the time since the button was clicked,
    # and this is the point where the request actually gets persisted and reviewer-visible.
    category = get_access_request_category(bot.bot_id, request_type)
    if not channel_authorized(category, channel):
        return slack.post_message(
            channel,
            "Sorry, data access requests of this type aren't available in this channel anymore. "
            "Please reach out to your data team directly.",
            thread_ts,
            token=bot.bot_token,
        )

    started = time.monotonic()
    ticket_id, found, lookups = _shared_lookups(fields, emails, started)
    deadline = started + AccessControlConfigs.NOTE_LOOKUPS_DEADLINE_SECONDS
    ticket = review_ticket(bot, channel, thread_ts, requester_id, ticket_id, fields, emails, deadline)
    batch = _Batch(
        bot=bot,
        request_type=request_type,
        channel=channel,
        thread_ts=thread_ts,
        requester_id=requester_id,
        reviewers=reviewers,
        fields=fields,
        ticket_id=ticket_id,
        principal_type=fields.get("principal_type", ""),
        found=found,
        lookups=lookups,
        total=len(emails),
        ticket=ticket,
    )
    sections = [_record_request(batch, index, user_email) for index, user_email in enumerate(emails, start=1)]
    return _deliver_review_message(batch, _review_message(ticket_id, requester_id, reviewers, sections, ticket.lines))


def _shared_lookups(fields: dict, emails: list[str], started: float) -> tuple[str, dict[str, dict], _Lookups]:
    """The ticket id as stored, the principals found for the emails and what the advisory notes read: everything the submission looks up, once."""
    # The form already refused a ticket id that isn't a Linear id; an old receiver (mid-rollout) may still send it as typed.
    raw_ticket_id = (fields.get("ticket_id") or "").strip()

    # One batch lookup for the whole submission rather than one full SCIM listing per email —
    # each listing paginates the entire workspace, so doing it per-email is what made
    # multi-email submissions time out (RQ's 30s job_timeout) once there was more than one.
    if fields.get("principal_type", "") == "Service principals":
        found = principals.find_service_principals_by_emails(emails)
    else:
        found = principals.find_users_by_emails(emails)
    return normalise_ticket_id(raw_ticket_id) or raw_ticket_id, found, _read_lookups(fields, emails, started)


def _deliver_review_message(batch: _Batch, message: str) -> str:
    """Post the review message into the thread (split into Slack-sized chunks) and record it in the thread's history; returns the last chunk's ts."""
    ts = batch.thread_ts
    for chunk in slack.split_message(message):
        ts = slack.post_message(batch.channel, chunk, batch.thread_ts, token=batch.bot.bot_token)
    record_thread_messages(batch.thread_ts, {"role": "assistant", "content": message})
    return ts


def _to_verified(
    fields: dict,
    ticket_id: str,
    principal_type: str,
    user_email: str,
    display_name: str,
    principal: str,
) -> VerifiedAccessRequest:
    """Combine the form's shared fields with one email's resolved principal; also the source of the DB row's columns."""
    return VerifiedAccessRequest(
        ticket_id=ticket_id,
        display_name=display_name,
        user_email=user_email,
        principal=principal,
        filter_column=fields.get("filter_column", ""),
        allowed_value=fields.get("allowed_value", ""),
        scope_column=fields.get("scope_column", ""),
        scope_value=fields.get("scope_value", ""),
        principal_type=principal_type,
        groups=fields.get("groups") or [],
        tags=fields.get("tags") or [],
    )


def _read_lookups(fields: dict, emails: list[str], started: float) -> _Lookups:
    """Read what the notes need, once per submission. A lookup that fails, times out or finds the time used up is logged (no values) and left
    as None.

    Args:
        started: `time.monotonic()` when the submission began its lookups; they share `NOTE_LOOKUPS_DEADLINE_SECONDS` from then.
    """
    deadline = started + AccessControlConfigs.NOTE_LOOKUPS_DEADLINE_SECONDS
    rules = _read_rules(deadline)
    workspace_groups = _read_groups(deadline) if fields.get("groups") else None
    reviews = _read_reviews(fields, emails, rules, deadline) if rules is not None else None
    return _Lookups(rules, workspace_groups, reviews)


def _lookup_timeout(deadline: float) -> float:
    return remaining_budget(deadline, time.monotonic(), AccessControlConfigs.NOTE_CHECK_TIMEOUT_SECONDS)


def _read_rules(deadline: float) -> list[dict] | None:
    """The rules of the base branch, or None. The repository settings are read through the bounded lookups too: a database error there must
    not fail the submission."""
    try:
        repo = parse_repo_settings(access_control_lookups.skill_body(AccessControlConfigs.REPO_SETTINGS_SKILL, _lookup_timeout(deadline)))
        return rule_entries(access_control_lookups.base_rules_text(repo, _lookup_timeout(deadline)))
    except (CheckUnavailableError, RepoSettingsError) as exc:
        log.warning("Could not read the existing access rules for the reviewer notes: %s", exc)
        return None


def _read_groups(deadline: float) -> set[str] | None:
    try:
        return access_control_lookups.workspace_group_names(_lookup_timeout(deadline))
    except CheckUnavailableError as exc:
        log.warning("Could not read the workspace groups for the reviewer notes: %s", exc)
        return None


def _read_reviews(fields: dict, emails: list[str], rules: list[dict], deadline: float) -> dict[str, list[str]] | None:
    try:
        location_rows, tag_rows = access_control_lookups.form_reference_rows(_lookup_timeout(deadline))
        return review_requests(fields, emails, rules, location_rows, tag_rows, deadline)
    except CheckUnavailableError as exc:
        log.warning("Could not review the requests for the reviewer notes: %s", exc)
        return None


def _principal_note(user_email: str, principal: dict | None) -> str:
    if principal is None:
        template = AccessControlConfigs.NOTE_SERVICE_PRINCIPAL_NEW
    elif principal.get("active") is False:
        template = AccessControlConfigs.NOTE_SERVICE_PRINCIPAL_INACTIVE
    else:
        template = AccessControlConfigs.NOTE_SERVICE_PRINCIPAL_EXISTS
    name = (principal or {}).get("displayName") or service_principal_name(user_email)
    return template.format(name=name)


def _review_lines(findings: list[str] | None) -> list[str]:
    """The lines for one person's review: its findings, "nothing unusual" when the model reviewed them and found none, or "could not check" when
    the review did not cover them (None)."""
    if findings is None:
        return [AccessControlConfigs.NOTE_COULD_NOT_CHECK.format(what="the request against the existing rules and the synced locations and tags")]
    return [AccessControlConfigs.NOTE_REVIEW.format(note=note) for note in findings] or [AccessControlConfigs.NOTE_REVIEW_NONE]


def _request_notes(verified: VerifiedAccessRequest, principal: dict | None, lookups: _Lookups) -> list[str]:
    """The advisory notes for one request: whether its service principal exists, whether the person already has a rule, which requested groups
    the workspace lacks, and what the review model found abnormal about it next to the existing rules and the synced locations and tags (the
    `access-request-review` skill says what to look for). Text only: nothing in the approval reads them."""
    notes = []
    if verified.principal_type == "Service principals":
        notes.append(_principal_note(verified.user_email, principal))

    if lookups.rules is None:
        notes.append(AccessControlConfigs.NOTE_COULD_NOT_CHECK.format(what="whether the person already has an access rule"))
    else:
        people = {str(rule["user_email"]).strip().lower() for rule in lookups.rules}
        notes.append(AccessControlConfigs.NOTE_RULE_EXISTING if verified.user_email in people else AccessControlConfigs.NOTE_RULE_NEW)

    notes.extend(_review_lines(None if lookups.reviews is None else lookups.reviews.get(verified.user_email)))

    if verified.groups and lookups.workspace_groups is None:
        notes.append(AccessControlConfigs.NOTE_COULD_NOT_CHECK.format(what="the requested groups"))
    else:
        notes.extend(AccessControlConfigs.NOTE_GROUP_MISSING.format(group=g) for g in verified.groups if g not in lookups.workspace_groups)
    return notes


def _review_section(
    bot_id: str, index: int, total: int, row: AccessRequest, verified: VerifiedAccessRequest, principal_missing: bool, notes: list[str]
) -> str:
    """Render one email's sub-request block, including how a reviewer approves or rejects it."""
    expires_line = f"expires_at: {row.expires_at.strftime('%Y-%m-%d %H:%M UTC')}"
    warning_line = (
        f":warning: The user `{verified.user_email}` was not found in Databricks — please verify before approving.\n"
        if principal_missing
        else ""
    )
    notes_block = "".join(f"• {note}\n" for note in notes)
    return (
        f"*Request {index} of {total}* (id: `{row.id}`)\n"
        f"{verified.to_mrkdwn(extra_lines=[expires_line])}\n"
        f"{warning_line}"
        f"{notes_block}"
        f"Reply `@{bot_id} approve data access request {row.id}` to approve, or "
        f"`@{bot_id} reject data access request {row.id}` to reject."
    )


def _review_message(ticket_id: str, requester_id: str | None, reviewers: list[str], sections: list[str], ticket_lines: list[str] | None = None) -> str:
    """Join the per-email sections into the single review-request message posted to the thread."""
    reviewer_mentions = ", ".join(f"<@{r}>" for r in reviewers) or "the data team"
    header = (
        f"*Data Access Request* — {len(sections)} sub-request(s) for ticket `{ticket_id}`\n"
        f"User <@{requester_id}> requests adding data access for the following:\n\n"
    )
    if ticket_lines:
        header += "".join(f"{line}\n" for line in ticket_lines) + "\n"
    footer = f"\nPlease help review: {reviewer_mentions}"
    divider = "\n" + "─" * 24 + "\n\n"
    return header + divider.join(sections) + footer


def _resolve_principal(user_email: str, principal_type: str, record: dict | None) -> tuple[str, str, bool]:
    """Soft-resolve a submitted email to its Databricks display_name/principal.

    Args:
        user_email: The submitted email.
        principal_type: "Service principals" or "Users", from the form.
        record: This email's pre-fetched SCIM match (from a batch lookup covering every
            email in the submission), or None if no match was found.

    Returns:
        (display_name, principal, principal_missing) — principal_missing is True only for
        the "Users" path (users aren't created by this bot, so a missing one is flagged as a
        warning rather than a hard refusal; approval re-verifies for real — see review.py).
        The "Service principals" path is never "missing": this workflow is what creates the
        principal on approval, so not finding one yet is expected, not a warning.
    """
    if principal_type == "Service principals":
        if record:
            return record["displayName"], record["applicationId"], False
        return service_principal_name(user_email), "(created on approval)", False

    if record:
        return record.get("userName", user_email), user_email, False
    return user_email, "(does not exist)", True
