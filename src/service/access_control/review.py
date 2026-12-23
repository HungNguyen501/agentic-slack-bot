"""Deterministic reviewer approve/reject/cancel handling for data access requests.

This bypasses the LLM tool-calling loop entirely (see reply_to_mention in worker/tasks.py) — the
user chose exact-keyword detection over LLM-inferred intent, so this is plain, testable
control flow rather than another agent tool.
"""
import logging
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import NamedTuple

from domain.access_control.access_control_rules import format_service_principals_snapshot
from domain.access_control.access_request_submission import VerifiedAccessRequest
from domain.access_control.cancel_plan import pull_request_in_repo, pull_request_number
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import (
    CheckUnavailableError,
    CredentialStoreError,
    DecisionBusyError,
    GroupRollbackError,
    NothingToChangeError,
    PullRequestBaseError,
)
from domain.access_control.repo_settings import DataPlatformRepo
from domain.bots.models import BotConfig
from infra.db.access_request_categories import channel_authorized, get_access_request_category
from infra.db.access_requests import (
    AccessRequest,
    clear_provisioned,
    decision_lock,
    get_access_request,
    list_approved_access_requests,
    list_approved_for_principal,
    mark_provisioned,
    record_principal_id,
    replace_ticket_pr_urls,
    update_access_request_status,
)
from service.access_control import cancel, data_platform_repo, principals, service_principal_credentials, service_principals
from service.access_control.verified import to_verified, verified_of
from shared.configs import GithubConfigs

log = logging.getLogger("service.access_control.review")


def parse_review_command(question: str) -> tuple[str, list[str]] | None:
    """Detect an "approve ..."/"reject ..."/"cancel ..."/"confirm cancel ..." message and pull out the request ids it references.

    Args:
        question: The message text with the @mention already stripped.

    Returns:
        (decision, distinct_request_ids) when the message starts with one of the keywords, else None. The decision is "approve",
        "reject", "cancel" or "confirm cancel". Ids are de-duplicated case-insensitively so a repeated id (copy-paste accident)
        counts once, but two genuinely different ids are both returned — acting on just the first one
        silently would be surprising if someone meant to reference two different requests.
        "cancel" is an everyday word, so it counts only with an id in the message (and the caller asks `claims` whether the id is
        a request of this thread); "confirm cancel" is explicit and counts without one, so it can be asked for the id.
    """
    keyword = _keyword(question)
    if keyword is None:
        return None
    decision, rest = keyword

    distinct_ids = _distinct_ids(rest)
    if decision == AccessControlConfigs.CANCEL_WORD and not distinct_ids:
        return None
    return decision, distinct_ids


def _word(text: str) -> tuple[str, str]:
    """The first word of the text with backticks and punctuation stripped, lower-cased, and the rest of the text."""
    # Reviewers often copy-paste the exact reply we suggest, backticks and all (e.g. "`approve <id>`").
    parts = text.split(maxsplit=1)
    return (parts[0].strip("`:,.").lower() if parts else ""), (parts[1] if len(parts) > 1 else "")


def _keyword(question: str) -> tuple[str, str] | None:
    """The decision the message starts with ("approve", "reject", "cancel" or "confirm cancel") and the text after it, or None."""
    first, rest = _word(question)
    if first == AccessControlConfigs.CONFIRM_WORD:
        second, after = _word(rest)
        return (f"{AccessControlConfigs.CONFIRM_WORD} {AccessControlConfigs.CANCEL_WORD}", after) if second == AccessControlConfigs.CANCEL_WORD else None
    if first in ("approve", "reject", AccessControlConfigs.CANCEL_WORD):
        return first, rest
    return None


def _distinct_ids(text: str) -> list[str]:
    """The request ids in the text, each once (compared ignoring letter case), in the order they appear."""
    seen = set()
    distinct_ids = []
    for m in AccessControlConfigs.REQUEST_ID_RE.findall(text):
        if m.lower() not in seen:
            seen.add(m.lower())
            distinct_ids.append(m)
    return distinct_ids


def claims(bot: BotConfig, thread_ts: str, decision: str, request_ids: list[str]) -> bool:
    """Whether the review path handles this message (or the agent does). Everything but a bare `cancel` is claimed; a `cancel <id>`
    is claimed only when some id is an access request of this thread, so "cancel <schedule id>" still reaches the agent."""
    if decision != AccessControlConfigs.CANCEL_WORD:
        return True
    return any(cancel.is_request_of_thread(bot, thread_ts, request_id) for request_id in request_ids)


def handle_review_decision(
    bot: BotConfig,
    channel: str,
    thread_ts: str,
    user_id: str | None,
    decision: str,
    request_id: str | None,
) -> str:
    """Act on an "approve <request_id>"/"reject <request_id>" reply.

    Args:
        bot: Per-bot config (bot_id used to scope the Supabase lookup).
        channel: Slack channel the reply was posted in.
        thread_ts: Thread timestamp — a request_id must belong to this thread to be actioned.
        user_id: Slack user ID of the person replying.
        decision: "approve", "reject", "cancel" or "confirm cancel" (already lowercased/stripped by the caller).
        request_id: The access_requests.id the reviewer referenced, or None if they replied
            with the bare keyword and no id.

    Returns:
        A reply string — always something concrete (missing id, invalid/foreign id, already
        handled, expired, wrong reviewer, rejected, or approved). The caller only reaches this
        function once the message already starts with "approve"/"reject", so there's no
        ambiguous case to fall through to the normal agent flow for.
    """
    if not request_id:
        if decision in (AccessControlConfigs.CANCEL_WORD, f"{AccessControlConfigs.CONFIRM_WORD} {AccessControlConfigs.CANCEL_WORD}"):
            return AccessControlConfigs.CANCEL_NEEDS_ID.format(command=f"{AccessControlConfigs.CONFIRM_WORD} {AccessControlConfigs.CANCEL_WORD}")
        return "Please include the request id, e.g. `approve <request_id>` or `reject <request_id>`."

    if decision == AccessControlConfigs.CANCEL_WORD:
        return cancel.preview_cancel(bot, thread_ts, user_id, request_id)
    if decision == f"{AccessControlConfigs.CONFIRM_WORD} {AccessControlConfigs.CANCEL_WORD}":
        return cancel.confirm_cancel(bot, thread_ts, user_id, request_id)

    row = get_access_request(bot.bot_id, request_id, thread_ts)
    refusal = _refusal(row, request_id, user_id)
    if refusal is not None:
        return refusal

    try:
        with decision_lock(row.ticket_id, row.user_email):
            return _decide(bot, thread_ts, user_id, decision, request_id)
    except DecisionBusyError:
        return AccessControlConfigs.DECISION_BUSY.format(ticket=row.ticket_id, email=row.user_email)


def _refusal(row: AccessRequest | None, request_id: str, user_id: str | None) -> str | None:
    """The reply that refuses a decision on this request (it is missing, already decided, expired, or the user is no reviewer), or None."""
    if not row:
        return f"No pending request found with id `{request_id}` in this thread."

    # Terminal states are reported regardless of who's asking (requester or reviewer) —
    # nothing left to do either way, so this is checked before the reviewer-only gate below.
    if row.status != "pending":
        return f"Request `{request_id}` has already been {row.status} and can't be changed."

    if datetime.now(UTC) > row.expires_at:
        return (
            f"Request `{request_id}` expired at {row.expires_at.strftime('%Y-%m-%d %H:%M UTC')} "
            "(24h limit) and can no longer be approved or rejected by anyone. Please submit a new request."
        )

    if user_id not in row.reviewers:
        return "You are not listed as a reviewer for this request."
    return None


def _decide(bot: BotConfig, thread_ts: str, user_id: str | None, decision: str, request_id: str) -> str:
    """Approve or reject, with the ticket's and the email's locks held. The request is read again: the first read, made to know which locks
    to take, may be older than a decision that finished while this one waited for them."""
    row = get_access_request(bot.bot_id, request_id, thread_ts)
    refusal = _refusal(row, request_id, user_id)
    if refusal is not None:
        return refusal

    if decision == "reject":
        update_access_request_status(row.id, "rejected")
        return f"Request `{request_id}` rejected by <@{user_id}>."
    return _approve(bot, row, user_id)


@dataclass(frozen=True)
class _Resolved:
    """The principal a rule is written for: its display name, the principal (applicationId or email), the service principal's SCIM resource
    (None for a user), a note on the group memberships a reactivated principal kept, whether this attempt created or reactivated the principal
    (`changed_now`) and whether the request owns it, so a failed approval may deactivate it (`owned`)."""

    display_name: str
    principal: str
    service_principal: dict | None = None
    warning: str = ""
    changed_now: bool = False
    owned: bool = False

    @property
    def service_principal_id(self) -> str | None:
        return self.service_principal["id"] if self.service_principal else None


def _approve(bot: BotConfig, row: AccessRequest, approver_id: str) -> str:
    """Resolve the principal, store a service principal's credentials, add its groups, open the data-platform PR, and mark the request approved.
    Everything that can refuse runs first (`_preflight`), before the principal is touched, except the rules file check that depends on the
    principal's resolved name (`_resolved_identity_refusal`), which runs before credentials are stored or groups granted."""
    preflight = _preflight(bot, row)
    if isinstance(preflight, str):
        return preflight

    resolved = _resolve_principal(row)
    if isinstance(resolved, str):
        return resolved
    refusal = _resolved_identity_refusal(preflight.repo, row, resolved)
    if refusal:
        return refusal
    added_groups: dict[str, str] = {}
    if resolved.service_principal is not None:
        refusal, added_groups = _store_credentials_and_grant(preflight.repo, row, resolved)
        if refusal:
            return refusal
    return _publish_and_reply(preflight, row, approver_id, resolved, added_groups)


def _publish_and_reply(approval: "_Approval", row: AccessRequest, approver_id: str, resolved: _Resolved, added_groups: dict[str, str]) -> str:
    """Publish the approval, record it and return the reply: the approval's, or the refusal of a request that adds nothing or whose rules file
    can't take its rule."""
    pr_url, refusal, merged = _open_pull_request_or_undo(approval, row, resolved, added_groups)
    if refusal is not None:
        return refusal
    _record_approval(approval, row, resolved, pr_url)

    log.info("Access request %s approved by %s; PR: %s", row.id, approver_id, pr_url)
    if merged:
        return AccessControlConfigs.APPROVE_ALREADY_MERGED.format(id=row.id, approver=approver_id, url=pr_url) + resolved.warning
    return (
        f"Request `{row.id}` approved by <@{approver_id}>. PR opened: {pr_url}\n"
        "Merging this PR on GitHub applies the change — merging to the base branch triggers "
        f"{approval.repo.name}'s CI/CD, which deploys it to production (GA) automatically. No separate "
        "deploy step is needed; just approve and merge the PR itself once it looks right." + resolved.warning
    )


def _open_pull_request_or_undo(
    approval: "_Approval", row: AccessRequest, resolved: _Resolved, added_groups: dict[str, str]
) -> tuple[str | None, str | None, bool]:
    """Open the pull request: (its url, None, False), or (None, the refusal, False) after undoing what the failed attempt made usable (the request
    stays pending). (the url of a merged pull request, None, True) when an earlier attempt already published the request and it was merged."""
    try:
        return _open_pull_request(approval, row, resolved), None, False
    except NothingToChangeError:
        merged_url = _merged_publication(approval.repo, row, resolved)
        if merged_url is not None:
            return merged_url, None, True
        # A pending request has no cancel to take back a principal this request made usable, so it is deactivated again, as after any failure.
        undo = _deactivate_again(row, resolved)
        # A principal the request owns is not left with memberships this attempt added: the request stays pending and has no cancel. One it
        # does not own keeps its setup, which the reply says (APPROVE_NOTHING_TO_CHANGE_PRINCIPAL).
        groups = "" if undo is _Undo.NOT_OWNED else _groups_suffix(row, resolved, added_groups)
        return None, _nothing_to_change_reply(row, resolved, approval.repo.base_branch, undo) + groups, False
    except CheckUnavailableError:
        # The file changed since the pre-flight read it, or the identity the principal gave the rule made it unreadable: nothing was opened.
        repo = approval.repo
        refusal = AccessControlConfigs.APPROVE_RULES_NOT_EDITABLE.format(id=row.id, path=repo.rules_path, base=repo.base_branch)
        return None, refusal + _groups_suffix(row, resolved, added_groups) + _undo_suffix(_deactivate_again(row, resolved), resolved), False
    except Exception:
        # Any other failure before the pull request is known to be open (the principals listing for the snapshot, GitHub): the request stays
        # pending and has no cancel, so what this attempt made usable is taken back, as for a refusal, and the failure goes on to RQ. A failure of
        # the records is not handled this way: the pull request is open by then.
        if _publication_may_exist(approval.repo, row, resolved):
            raise
        _groups_suffix(row, resolved, added_groups)
        _deactivate_again(row, resolved)
        raise


def _merged_publication(repo: DataPlatformRepo, row: AccessRequest, resolved: _Resolved) -> str | None:
    """The merged pull request that already carries the request, which an earlier attempt published and failed to record: the rule is live, so
    the approval is recorded against that pull request instead of being refused and taking back what the rule needs. Whether the request owns
    its principal does not matter here, only the deactivation depends on it. A lookup that fails is not an answer: it propagates, with nothing
    taken back, and the retry asks again."""
    url = data_platform_repo.merged_publication(repo, row.ticket_id, to_verified(row, resolved.display_name, resolved.principal), row.created_at)
    if url:
        log.warning("Request %s: its rule is already merged in %s; the approval is recorded against it", row.id, url)
    return url


def _publication_may_exist(repo: DataPlatformRepo, row: AccessRequest, resolved: _Resolved) -> bool:
    """Whether what a failed attempt made usable must stay: the request's rule is already in the ticket's open pull request, or in a merged one
    (an earlier attempt published it and failed to record it), so it grants through that principal and its groups; or whether it can't be told,
    since taking access back from a live rule costs more than leaving a failed approval's principal active until the retry. Only a confirmed
    absence of any publication lets the caller undo."""
    verified = to_verified(row, resolved.display_name, resolved.principal)
    try:
        published = data_platform_repo.rule_in_open_pull_request(repo, row.ticket_id, verified) or bool(
            data_platform_repo.merged_publication(repo, row.ticket_id, verified, row.created_at)
        )
    except Exception:
        log.exception("Request %s failed and whether its rule is published could not be checked: its principal and groups are kept", row.id)
        return True
    if published:
        log.warning("Request %s failed, but its rule is already published: its principal and groups are kept", row.id)
    return published


def _resolved_identity_refusal(repo: DataPlatformRepo, row: AccessRequest, resolved: _Resolved) -> str | None:
    """The reply that refuses the approval because the rule under the identity the principal resolved to can't be written, or None. The
    pre-flight can't know that identity (a principal is resolved by creating or reactivating it), so what depends on it is decided here: a rule
    that is edited under one name may have to be appended under another (a flow list, a block list followed by another key). Run before
    credentials are stored and groups granted, so what is left to undo is a principal this attempt made or reactivated (`_deactivate_again`)."""
    try:
        problem = data_platform_repo.rules_problem(repo, to_verified(row, resolved.display_name, resolved.principal))
    except Exception:
        # A GitHub read that fails here leaves the principal this attempt made or reactivated usable, with a request that stays pending, unless a
        # retry of an approval that was already published (its rule is in a pull request) failed: that principal makes the rule grant.
        if not _publication_may_exist(repo, row, resolved):
            _deactivate_again(row, resolved)
        raise
    if not problem:
        return None
    reply = problem.format(id=row.id, path=repo.rules_path, base=repo.base_branch, email=row.user_email)
    return reply + _undo_suffix(_deactivate_again(row, resolved), resolved)


class _TicketCheck(NamedTuple):
    """What the ticket already has: the reply that refuses the approval (or None) and its open pull request (url, number), None when there is none."""

    refusal: str | None
    open_pull_request: tuple[str, int] | None


def _latest_base_branch(repo: DataPlatformRepo, earlier: list[AccessRequest]) -> str | None:
    """The base branch the ticket's latest pull request in this repository was approved against (None when none is recorded): a branch kept
    after a merge is the one that pull request was opened from, so it is what the branch was built on, however many settings came before it
    (a branch deleted and made again under new settings has a newer pull request than the old ones)."""
    on_repo = [r for r in earlier if r.repo_settings and pull_request_number(r.pr_url) is not None and pull_request_in_repo(r.pr_url, GithubConfigs.OWNER, repo.name)]
    if not on_repo:
        return None
    return max(on_repo, key=lambda r: pull_request_number(r.pr_url)).repo_settings.get("base_branch")


def _ticket_check(repo: DataPlatformRepo, row: AccessRequest, earlier: list[AccessRequest]) -> _TicketCheck:
    """Refuse the approval because of what the ticket already has: requests approved under other settings, an open pull request or a retained
    branch built on another base branch, or a retained branch without the rules file the settings name."""
    # A ticket is one branch and pull request, edited under one set of settings: another approval under other settings would write to a
    # different file or base than the requests already on it, which a cancel of those would then refuse. Requests whose pull request is
    # merged are done with and don't count.
    conflicting = [r.id for r in earlier if r.repo_settings != asdict(repo) and not data_platform_repo.request_pull_request_merged(r.repo_settings, r.pr_url)]
    if conflicting:
        others = ", ".join(f"`{i}`" for i in conflicting)
        return _TicketCheck(AccessControlConfigs.APPROVE_TICKET_SETTINGS_CHANGED.format(id=row.id, ticket=row.ticket_id, others=others), None)

    try:
        open_pull_request = data_platform_repo.check_open_pull_request(repo, row.ticket_id)
    except PullRequestBaseError as exc:
        return _TicketCheck(
            AccessControlConfigs.APPROVE_PR_BASE_CHANGED.format(id=row.id, pr_url=exc.pr_url, ticket=row.ticket_id, base=exc.base, expected=repo.base_branch),
            None,
        )
    # With no open pull request a branch kept after a merge is reused as it is, not rebased: when it was built on another base branch than the
    # settings name now, the new pull request would carry that base's commits along with the requested rule.
    old = _latest_base_branch(repo, earlier)
    if open_pull_request is None and old not in (None, repo.base_branch) and data_platform_repo.ticket_branch_exists(repo, row.ticket_id):
        return _TicketCheck(AccessControlConfigs.APPROVE_BRANCH_BASE_CHANGED.format(id=row.id, ticket=row.ticket_id, old=old, expected=repo.base_branch), None)
    # The rules file is appended to on the ticket's branch once the principal exists: a branch that has none (it was edited by hand, or built
    # under another path) would fail the publication after Databricks was changed.
    if data_platform_repo.ticket_branch_lacks_rules_file(repo, row.ticket_id):
        return _TicketCheck(AccessControlConfigs.APPROVE_BRANCH_RULES_MISSING.format(id=row.id, ticket=row.ticket_id, path=repo.rules_path), None)
    return _TicketCheck(None, open_pull_request)


@dataclass(frozen=True)
class _Approval:
    """What an approval has read before it changes anything: the settings, the people with a rule on the base branch, the ticket's earlier pull
    requests found closed without merging, and the earlier requests that the pull request carrying this one will hold."""

    repo: DataPlatformRepo
    existing_emails: set[str]
    closed_pull_requests: list[str]
    on_pull_request: list[AccessRequest]


def _channel_refusal(bot: BotConfig, row: AccessRequest) -> str | None:
    """The reply that refuses the approval because the channel is no longer configured for the request's type, or None."""
    # Re-validate against access_request_categories rather than trusting the submission-time
    # snapshot — the category or this channel's entry in it may have been revoked since the
    # request was submitted, and approval is what actually writes to the data-platform repo.
    if channel_authorized(get_access_request_category(bot.bot_id, row.request_type), row.channel):
        return None
    return (
        f"Sorry, this channel is no longer configured for `{row.request_type}` requests, "
        f"so I can't approve `{row.id}`. Please reach out to your data team directly."
    )


def _nothing_to_change_reply(row: AccessRequest, resolved: _Resolved, base: str, undo: "_Undo") -> str:
    """The refusal for a request that adds nothing, and what became of a principal this request made usable (`_deactivate_again`; none: a service
    principal request says the principal and its groups stay set up)."""
    if undo is _Undo.NOT_OWNED:
        message = AccessControlConfigs.APPROVE_NOTHING_TO_CHANGE_PRINCIPAL if resolved.service_principal else AccessControlConfigs.APPROVE_NOTHING_TO_CHANGE
        return message.format(id=row.id, base=base)
    return AccessControlConfigs.APPROVE_NOTHING_TO_CHANGE.format(id=row.id, base=base) + _undo_suffix(undo, resolved)


def _undo_suffix(undo: "_Undo", resolved: _Resolved) -> str:
    """The sentence that tells a reviewer what became of the principal a refused approval had made usable."""
    if undo is _Undo.DEACTIVATED:
        return AccessControlConfigs.APPROVE_NOTHING_TO_CHANGE_DEACTIVATED
    if undo is _Undo.KEPT:
        return AccessControlConfigs.APPROVE_NOTHING_TO_CHANGE_KEPT.format(name=resolved.display_name)
    if undo is _Undo.FAILED:
        return AccessControlConfigs.APPROVE_STILL_ACTIVE.format(name=resolved.display_name)
    return ""


def _refresh_branch_and_check_rules(repo: DataPlatformRepo, row: AccessRequest, has_open_pull_request: bool) -> str | None:
    """The reply that refuses the approval because of the rules file, or None. It may fast-forward the ticket's kept branch.

    With no pull request open, a kept branch that has nothing of its own is brought up to the base branch first, so the rules checked are the ones
    the publication will edit. Refused here, before a service principal is created, only what the principal's name can't change: a file that is
    not rules YAML, an unreadable rule of the email, a file a new email's rule can't be appended to. Whether the request's own rule can be written
    depends on that name and is decided after the principal is resolved (`_resolved_identity_refusal`).
    """
    if not has_open_pull_request:
        data_platform_repo.refresh_stale_branch(repo, row.ticket_id)
    problem = data_platform_repo.rules_problem_before_principal(repo, row.ticket_id, row.user_email)
    if problem:
        return problem.format(id=row.id, path=repo.rules_path, base=repo.base_branch, email=row.user_email)
    return None


def _preflight(bot: BotConfig, row: AccessRequest) -> _Approval | str:
    """What the approval needs, or the reply that refuses it. Every read of GitHub the approval needs is made here: nothing is created before
    this returns (a kept ticket branch with nothing of its own is only brought up to the base branch), so a refusal, or a repository that can't
    be read, leaves nothing to clean up and no published pull request without its record."""
    refusal = _channel_refusal(bot, row)
    if refusal:
        return refusal

    # A missing or broken skill must refuse the approval, not leave a service principal behind.
    repo = data_platform_repo.repo_settings_or_refusal()
    if isinstance(repo, str):
        return repo

    earlier = [r for r in list_approved_access_requests(row.ticket_id) if r.id != row.id]
    check = _ticket_check(repo, row, earlier)
    if check.refusal:
        return check.refusal

    # The base branch's rules file is read here too, so a wrong path in the skill fails the approval while there is nothing to clean up
    # (opening the pull request reads it again later only to classify entries).
    emails = data_platform_repo.base_rule_emails(repo)
    problem = _refresh_branch_and_check_rules(repo, row, has_open_pull_request=check.open_pull_request is not None)
    if problem:
        return problem
    # A pull request closed by hand is replaced by a new one on the same branch, so the earlier requests that name one found closed without
    # merging are repointed at the new one after it is opened (a merged pull request's requests keep theirs, since their access is live).
    closed = data_platform_repo.closed_pull_request_urls(repo, {r.pr_url for r in earlier if r.pr_url})
    # A pull request closed because its branch was deleted took the rules of its requests with it: a new branch is made from the base branch and
    # would hold only this request's rule, while repointing those requests at it would promise access that merging it never grants.
    lost = [r.id for r in earlier if r.pr_url in closed]
    if lost and not data_platform_repo.ticket_branch_exists(repo, row.ticket_id):
        return AccessControlConfigs.APPROVE_BRANCH_GONE.format(id=row.id, ticket=row.ticket_id, others=", ".join(f"`{i}`" for i in lost))
    # The new pull request holds the requests on the open one and on the closed ones it replaces; those of a merged one are in the base branch.
    open_url = check.open_pull_request[0] if check.open_pull_request else None
    on_pull_request = [r for r in earlier if r.pr_url and (r.pr_url in closed or r.pr_url == open_url)]
    return _Approval(repo, emails, closed, on_pull_request)


def _open_pull_request(approval: _Approval, row: AccessRequest, resolved: _Resolved) -> str:
    """Open (or update) the ticket's pull request with this request's rule; returns its url. Nothing of the approval is recorded yet."""
    repo = approval.repo
    verified = to_verified(row, resolved.display_name, resolved.principal)
    sp_snapshot = (
        format_service_principals_snapshot(service_principals.list_service_principals())
        if row.principal_type == "Service principals"
        else None
    )
    pr_title, pr_body = _pull_request_text(row, verified, approval)
    return data_platform_repo.open_data_access_pr(repo, row.ticket_id, verified, sp_snapshot, pr_title, pr_body)


def _record_approval(approval: _Approval, row: AccessRequest, resolved: _Resolved, pr_url: str) -> None:
    """Record the approval once its pull request is open."""
    # Repointed before the approval is recorded: the database writes are the only steps left, and a failure of either leaves a request that
    # can be approved again (the repoint is repeated, finding nothing left to do), where the reverse order could leave an approved request
    # naming a closed pull request, whose cancel would then take the ticket's branch away from the new one.
    stale = [url for url in approval.closed_pull_requests if url != pr_url]
    if stale:
        replace_ticket_pr_urls(row.ticket_id, stale, pr_url)

    update_access_request_status(
        row.id,
        "approved",
        pr_url=pr_url,
        service_principal_id=resolved.service_principal_id,
        principal=resolved.principal,
        display_name=resolved.display_name,
        repo_settings=asdict(approval.repo),
    )


def _store_credentials_and_grant(repo: DataPlatformRepo, row: AccessRequest, resolved: _Resolved) -> tuple[str | None, dict[str, str]]:
    """Store the credentials of the request's service principal, then add it to the requested groups. Returns the reply that refuses the
    approval (or None) and the group memberships this attempt added ({name: id}), which a later refusal takes back (`_groups_suffix`).

    Before the pull request: a failure leaves the request pending and nothing opened, and the retry finds no expiry recorded and stores
    again. A principal this request owns (this attempt created or reactivated it, or an earlier attempt of it did) is deactivated again, on
    any failure of either step (the groups too, which are added only once the credentials are stored), so a failed approval does not leave it
    usable (a reactivated one may still hold secrets that have not expired).
    """
    try:
        service_principal_credentials.store_credentials(
            row.user_email, resolved.service_principal_id, resolved.display_name, resolved.principal, resolved.changed_now
        )
        added = service_principals.add_to_groups(resolved.service_principal, row.groups)
    except CredentialStoreError as exc:
        log.warning("Credentials of %s not stored for request %s: %s", resolved.display_name, row.id, exc)
        reply = AccessControlConfigs.APPROVE_CREDENTIALS_NOT_STORED.format(id=row.id, scope=AccessControlConfigs.CREDENTIAL_SCOPE, detail=exc)
        if _deactivate_again(row, resolved) is _Undo.FAILED:
            reply += AccessControlConfigs.APPROVE_STILL_ACTIVE.format(name=resolved.display_name)
        return reply, {}
    except GroupRollbackError as exc:
        log.error("Request %s: groups of %s left granted after a failed grant (%s)", row.id, resolved.display_name, exc.groups, exc_info=exc.__cause__)
        reply = AccessControlConfigs.APPROVE_GROUPS_ROLLBACK_FAILED.format(id=row.id, name=resolved.display_name, groups=_names(exc.groups))
        return reply + _undo_suffix(_deactivate_again(row, resolved), resolved), {}
    except Exception:
        # Not for a retry of an approval whose rule is already published: that principal makes the rule grant (`_publication_may_exist`).
        if not _publication_may_exist(repo, row, resolved):
            _deactivate_again(row, resolved)
        raise
    return None, added


def _groups_suffix(row: AccessRequest, resolved: _Resolved, added: dict[str, str]) -> str:
    """Take back the group memberships this attempt added and say what became of them: a refusal after the grant must not leave them usable while
    the request stays pending and, having no pull request, can't be cancelled. Memberships the principal had before are not touched, nor is the
    principal's active state (see `_deactivate_again`)."""
    if not added:
        return ""
    failed = service_principals.remove_from_groups(resolved.service_principal_id, added)
    if failed:
        # The reply is dropped when the failure that called for this clean-up goes on to RQ, so what is still granted is logged here.
        log.error(
            "Could not take back the groups added for request %s from service principal %s: still granted %s", row.id, resolved.service_principal_id, ", ".join(failed)
        )
        return AccessControlConfigs.APPROVE_GROUPS_NOT_REMOVED.format(name=resolved.display_name, groups=_names(failed))
    log.info("Took back the groups added for request %s: %s", row.id, ", ".join(added))
    return AccessControlConfigs.APPROVE_GROUPS_REMOVED.format(name=resolved.display_name, groups=_names(added))


def _names(names: Iterable[str]) -> str:
    return ", ".join(f"`{name}`" for name in names)


class _Undo(Enum):
    """What `_deactivate_again` did: nothing to undo (the request does not own the principal), deactivated it, left it because another approved
    request uses it, or failed and may have left it active."""

    NOT_OWNED = "not owned"
    DEACTIVATED = "deactivated"
    KEPT = "kept"
    FAILED = "failed"


def _deactivate_again(row: AccessRequest, resolved: _Resolved) -> _Undo:
    """Undo what the failed attempt may have made usable: deactivate a principal the request owns (see `_Resolved.owned`), unless another
    approved request uses it. A failure of the undo itself is logged and not raised: the caller's own error is the one to report."""
    if not resolved.owned:
        return _Undo.NOT_OWNED
    try:
        others = list_approved_for_principal(row.user_email, row.id, resolved.service_principal_id)
        if any(r.principal_type == "Service principals" and r.service_principal_id in (None, resolved.service_principal_id) for r in others):
            log.info("Not deactivating %s after a failed approval of %s: another approved request uses it", resolved.display_name, row.id)
            return _Undo.KEPT
        service_principals.deactivate_service_principal(resolved.service_principal_id)
    except Exception:
        log.exception("Could not deactivate %s after a failed approval of %s", resolved.display_name, row.id)
        return _Undo.FAILED
    service_principals.remember_inactive(row.user_email)
    return _Undo.DEACTIVATED


def _resolve_principal(row: AccessRequest) -> _Resolved | str:
    """The principal the rule is written for, creating the service principal when the request asks for one, or the reply that refuses the
    approval."""
    if row.principal_type == "Service principals":
        return _resolve_service_principal(row)

    # Submission only warned if the user wasn't found (so the request could still reach
    # review) — re-verify for real here, since approval is what actually writes the
    # principal into the data-platform repo. Never write a "does not exist" placeholder.
    record = principals.find_user_by_email(row.user_email)
    if not record:
        return (
            f"Cannot approve `{row.id}` — user `{row.user_email}` still doesn't exist in Databricks. "
            "Verify the email and try approving again once it does."
        )
    return _Resolved(record.get("userName", row.user_email), row.user_email)


def _resolve_service_principal(row: AccessRequest) -> _Resolved:
    """Find, create or reactivate the request's service principal and record whether this approval made it. The groups are added later, once
    its credentials are stored (`_store_credentials_and_grant`)."""
    # The record says this approval made the principal before it does (a failure in between would otherwise leave a retry finding it
    # active, and a later cancel would never deactivate it). A failed approval may leave the flag set; it counts only once approved.
    changed = []

    def before_change() -> None:
        changed.append(True)
        mark_provisioned(row.id)

    sp = service_principals.find_or_create_service_principal(row.user_email, before_change=before_change)
    # Owned: this attempt changed the principal, or an earlier attempt of this very request did (flag and id recorded) and its cleanup may not
    # have run. A principal that was already active and is not marked for this request is not ours to deactivate.
    owned = bool(changed) or (row.service_principal_provisioned and row.service_principal_id == sp["id"])
    warning = _record_ownership(row, sp, bool(changed))
    return _Resolved(sp["displayName"], sp["applicationId"], sp, warning, bool(changed), owned)


def _record_ownership(row: AccessRequest, sp: dict, changed: bool) -> str:
    """Record which principal this approval made, and return what the reviewer is told about it (empty when there is nothing to say).

    The principal is this approval's when it changed it now, or when an earlier attempt marked the request and recorded this very principal;
    the groups it kept are then reported. The flag is written before the Databricks call, so a marked request with no recorded id proves
    nothing: the call may have failed without changing anything and an administrator made the principal since. The flag is dropped and the
    reviewer told that a cancel will leave the principal active, since deactivating one that others may use is the worse mistake. When the
    earlier attempt recorded another principal, an administrator replaced it, and the flag is dropped quietly.
    """
    recorded = row.service_principal_id
    if changed or (row.service_principal_provisioned and recorded == sp["id"]):
        if recorded != sp["id"]:
            record_principal_id(row.id, sp["id"])
        return _retained_groups_warning(sp, row)
    if not row.service_principal_provisioned:
        return ""
    clear_provisioned(row.id)
    if recorded is not None:
        return ""
    return AccessControlConfigs.APPROVE_OWNERSHIP_UNKNOWN.format(name=sp.get("displayName")) + _retained_groups_warning(sp, row)


def _retained_groups_warning(sp: dict, row: AccessRequest) -> str:
    """A line for the reply when a reactivated principal still belongs to groups this request did not ask for: a cancel only deactivates a
    principal and leaves its memberships, so reactivating it brings back those of earlier requests. They are told, not removed: the bot
    can't tell which of them an administrator manages by hand."""
    kept = sorted(str(g.get("display")) for g in sp.get("groups", []) if g.get("display") and g.get("display") not in row.groups)
    if not kept:
        return ""
    return AccessControlConfigs.APPROVE_REACTIVATED_GROUPS.format(name=sp.get("displayName"), kept=", ".join(f"`{g}`" for g in kept))


def _pull_request_text(row: AccessRequest, verified: VerifiedAccessRequest, approval: _Approval) -> tuple[str, str]:
    """The pull request's title and body: one ticket is one branch and pull request, so the text covers the requests the pull request already
    holds (not those of an earlier, merged one, whose changes are in the base branch) plus this one (not yet marked approved, hence added
    explicitly). "Existing" means already in the base branch's rules, so earlier entries on this pull request stay classified the same on each
    refresh."""
    members = [(verified_of(r), r.requester_id) for r in approval.on_pull_request]
    members.append((verified, row.requester_id))
    return data_platform_repo.pull_request_text(row.ticket_id, members, approval.existing_emails)
