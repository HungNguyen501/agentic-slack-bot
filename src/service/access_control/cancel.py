"""Cancelling an approved data access request (RFC-010): a preview that changes nothing, then the steps, each safe to repeat.

Like approve and reject, this bypasses the LLM agent loop (see `review.py`): a destructive change to access is exact-keyword control flow.
"""
import logging
from dataclasses import asdict

from domain.access_control.access_control_rules import format_rules_entry, format_service_principals_snapshot
from domain.access_control.cancel_plan import CancelPlan, describe_steps, plan_cancel, pull_request_in_repo, pull_request_number
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import DecisionBusyError, RuleNotRemovableError
from domain.access_control.repo_settings import DataPlatformRepo
from domain.bots.models import BotConfig
from infra.db.access_requests import (
    AccessRequest,
    cancel_access_request,
    decision_lock,
    get_access_request,
    list_approved_access_requests,
    list_approved_for_principal,
    other_request_provisioned,
)
from service.access_control import data_platform_repo, service_principals
from service.access_control.verified import verified_of
from shared.configs import GithubConfigs

log = logging.getLogger("service.access_control.cancel")


def is_request_of_thread(bot: BotConfig, thread_ts: str, request_id: str) -> bool:
    """Whether the id names an access request of this bot and thread (so a `cancel <id>` about something else, a schedule for example, is not claimed)."""
    return get_access_request(bot.bot_id, request_id, thread_ts) is not None


def preview_cancel(bot: BotConfig, thread_ts: str, user_id: str | None, request_id: str) -> str:
    """Say what confirming a cancel would do; change nothing."""
    checked = _check(bot, thread_ts, user_id, request_id)
    if isinstance(checked, str):
        return checked
    row, plan, _ = checked
    steps = "\n".join(f"• {line}" for line in describe_steps(plan, row.pr_url))
    return AccessControlConfigs.CANCEL_PREVIEW.format(id=row.id, steps=steps)


def confirm_cancel(bot: BotConfig, thread_ts: str, user_id: str | None, request_id: str) -> str:
    """Carry a cancel out: remove the rule, deactivate the principal, close or refresh the pull request, then mark the request cancelled.

    Every step checks before it acts and the status changes last, so a failure part-way leaves the request approved and confirming again
    finishes the rest. Exceptions from GitHub or Databricks propagate to the caller, which tells the reviewer something went wrong.
    """
    row = get_access_request(bot.bot_id, request_id, thread_ts)
    if row is None:
        return AccessControlConfigs.CANCEL_NOT_FOUND.format(id=request_id)
    try:
        # The check and the plan are read under the lock too: a plan made before a concurrent approval joined the ticket would be stale.
        with decision_lock(row.ticket_id, row.user_email):
            return _confirm(bot, thread_ts, user_id, request_id)
    except DecisionBusyError:
        return AccessControlConfigs.DECISION_BUSY.format(ticket=row.ticket_id, email=row.user_email)


def _confirm(bot: BotConfig, thread_ts: str, user_id: str | None, request_id: str) -> str:
    checked = _check(bot, thread_ts, user_id, request_id)
    if isinstance(checked, str):
        return checked
    row, plan, repo = checked

    pr_state, refusal = _settle_github(repo, row, plan)
    if refusal:
        return refusal
    if plan.deactivate_principal:
        service_principals.deactivate_service_principal(row.service_principal_id)
        service_principals.remember_inactive(row.user_email)
    if not plan.close_pull_request and pr_state == "open" and plan.pr_number is not None:
        _refresh_pull_request(repo, row, plan.pr_number)

    if not cancel_access_request(row.id, user_id):
        return AccessControlConfigs.CANCEL_ALREADY_DONE.format(id=row.id)
    log.info("Access request %s cancelled by %s (pr=%s deactivated=%s)", row.id, user_id, plan.pr_state, plan.deactivate_principal)
    steps = "\n".join(f"• {line}" for line in describe_steps(plan, row.pr_url))
    return AccessControlConfigs.CANCEL_DONE.format(id=row.id, user=user_id, steps=steps)


def _settle_github(repo: DataPlatformRepo, row: AccessRequest, plan: CancelPlan) -> tuple[str, str | None]:
    """Everything a cancel does on GitHub before the principal is touched: the rule comes off the branch (or is checked, when it stays), the pull
    request is closed when this was its last request, and its state is read again.

    Returns:
        The pull request's state at the last read and the reply that refuses the cancel, or None.
    """
    # The order is deliberate. The rule is off the branch first, so a merge from here on deploys without it; then the pull request is closed
    # when this was its last request, and only then is its state read again, for any pull request that was not merged when read first (a
    # closed one can be reopened and merged). A merge that carried the rule made the change live and the principal must stay; one that came
    # after the rule was taken off did not. Closing before the read means a merge between the read and a later close can't happen at all for a
    # pull request the cancel closes.
    try:
        _settle_rule(repo, row, plan)
    except RuleNotRemovableError:
        return plan.pr_state, AccessControlConfigs.CANCEL_RULE_NOT_REMOVABLE.format(id=row.id, pr_url=row.pr_url)
    if plan.close_pull_request:
        data_platform_repo.discard_branch(repo, row.ticket_id, plan.pr_number, close_pull_request=plan.pr_state == "open")
    pr_state = plan.pr_state
    if plan.pr_number is not None and plan.pr_state != "merged":
        pr_state = data_platform_repo.pull_request_state(repo, plan.pr_number)
        if pr_state == "merged" and data_platform_repo.rule_in_merged_pull_request(repo, plan.pr_number, _entry(row), row.user_email):
            return pr_state, AccessControlConfigs.CANCEL_MERGED.format(id=row.id, pr_url=row.pr_url)
    return pr_state, None


def _check(bot: BotConfig, thread_ts: str, user_id: str | None, request_id: str) -> tuple[AccessRequest, CancelPlan, DataPlatformRepo] | str:
    """The request, what cancelling it would do and the repository settings it would use, or the reply that refuses (the preview and the
    confirmation share every refusal)."""
    row = get_access_request(bot.bot_id, request_id, thread_ts)
    if row is None:
        return AccessControlConfigs.CANCEL_NOT_FOUND.format(id=request_id)
    if row.status == "pending":
        return AccessControlConfigs.CANCEL_STILL_PENDING.format(id=row.id)
    if row.status != "approved":
        return AccessControlConfigs.CANCEL_ALREADY_CLOSED.format(id=row.id, status=row.status)
    if user_id not in row.reviewers:
        return AccessControlConfigs.CANCEL_NOT_REVIEWER

    located = _locate_pull_request(row)
    if isinstance(located, str):
        return located
    repo, pr_state = located

    others_on_ticket = _pull_request_mates(row)
    plan = plan_cancel(
        principal_type=row.principal_type,
        principal_name=row.display_name,
        pr_url=row.pr_url,
        pr_state=pr_state,
        other_ids_on_ticket=[r.id for r in others_on_ticket],
        other_ids_same_email=[r.id for r in _principal_dependents(row)],
        provisioned=_provisioned(row),
        principal_id=row.service_principal_id,
        keep_rule=_rule_still_needed(repo, row, others_on_ticket),
    )
    return row, plan, repo


def _locate_pull_request(row: AccessRequest) -> tuple[DataPlatformRepo, str] | str:
    """The repository settings and the state ("open", "closed", or "merged" without this rule) of the request's pull request, or the reply that
    refuses: the skill is unusable, names other settings than the approval used, or the pull request is merged with the rule."""
    repo = data_platform_repo.repo_settings_or_refusal()
    if isinstance(repo, str):
        return repo

    # The pull request number means something only in the repository it was opened in, and the branch and files only under the settings the
    # approval used: with others, a rule could be looked for in the wrong file or branch and be reported as already gone. A request whose
    # settings were never recorded can't be told from one that used others, so it is refused too (V24 recorded the earlier ones).
    if not pull_request_in_repo(row.pr_url, GithubConfigs.OWNER, repo.name):
        return AccessControlConfigs.CANCEL_REPO_CHANGED.format(id=row.id, pr_url=row.pr_url, repo=repo.name)
    if row.repo_settings is None:
        return AccessControlConfigs.CANCEL_SETTINGS_UNKNOWN.format(id=row.id, pr_url=row.pr_url)
    if row.repo_settings != asdict(repo):
        return AccessControlConfigs.CANCEL_SETTINGS_CHANGED.format(id=row.id, pr_url=row.pr_url)

    pr_number = pull_request_number(row.pr_url)
    pr_state = data_platform_repo.pull_request_state(repo, pr_number) if pr_number is not None else "closed"
    # A merged pull request makes the change live and refuses the cancel, unless what it merged does not hold this rule: a cancel that removed
    # the rule from the branch and then failed before finishing, whose pull request was merged before the retry, has nothing left to take back.
    # What it merged is read at its own merge commit: the base branch may have changed since, or the rule been edited after the merge.
    if pr_state == "merged" and data_platform_repo.rule_in_merged_pull_request(repo, pr_number, _entry(row), row.user_email):
        return AccessControlConfigs.CANCEL_MERGED.format(id=row.id, pr_url=row.pr_url)
    # Every cleanup below works on the ticket's branch, not on the recorded pull request: another open pull request on that branch (a later
    # approval opened it after this one's was closed, and its record was not repointed) would lose its rule, or its branch.
    if pr_number is not None:
        open_url = data_platform_repo.other_open_pull_request(repo, row.ticket_id, pr_number)
        if open_url:
            return AccessControlConfigs.CANCEL_OTHER_PULL_REQUEST.format(id=row.id, pr_url=row.pr_url, open_url=open_url)
    return repo, pr_state


def _pull_request_mates(row: AccessRequest) -> list[AccessRequest]:
    """The other approved requests on this request's pull request. A ticket's earlier requests whose pull request merged (and a later request
    opened another one) are not on it: their rules are on the base branch, which `rule_on_base_branch` accounts for, and they must not keep an
    emptied pull request open or be listed in its text."""
    return [r for r in list_approved_access_requests(row.ticket_id) if r.id != row.id and r.pr_url and r.pr_url == row.pr_url]


def _principal_dependents(row: AccessRequest) -> list[AccessRequest]:
    """The other approved requests that need this request's service principal: those for a service principal whose recorded principal is this
    one, whatever their email (`a@x` and `svc-a@x` name one principal), and those with the same email that recorded none. A request for a user
    is about another Databricks identity, and one that recorded another principal is about a replacement of this one (the principal was
    deleted and made again). A request with no recorded id is kept as a dependent: it can't be told from one that needs this principal, and
    deactivating a principal somebody uses is the harm to avoid."""
    return [
        r
        for r in list_approved_for_principal(row.user_email, row.id, row.service_principal_id)
        if r.principal_type == "Service principals" and r.service_principal_id in (None, row.service_principal_id)
    ]


def _provisioned(row: AccessRequest) -> bool:
    """Whether the bot made the principal this request records: this request's approval did, or another request's did for the same principal."""
    if row.service_principal_provisioned:
        return True
    return bool(row.service_principal_id) and other_request_provisioned(row.id, row.service_principal_id)


def _entry(row: AccessRequest) -> str:
    return format_rules_entry(verified_of(row))


def _rule_still_needed(repo: DataPlatformRepo, row: AccessRequest, others_on_ticket: list[AccessRequest]) -> bool:
    """Whether the rule must stay as it is: approvals upsert into a rule (its groups and tags are added to the one with the same key), so
    two requests can share one rule, and a rule the base branch already has was never appended at all. It stays when everything this request
    asked for is also granted by the base branch's rule or by another request on the pull request; otherwise the cancel takes off what only
    this request granted."""
    return data_platform_repo.granted_by_others(repo, verified_of(row), [verified_of(other) for other in others_on_ticket])


def _settle_rule(repo: DataPlatformRepo, row: AccessRequest, plan: CancelPlan) -> None:
    """Take what this request added off the ticket's branch (its groups and tags, or the whole rule when it is new), or, when everything it asked
    for is granted by the base branch or another request, only check that the branch holds nothing else for this person that no approval
    accounts for.

    Raises:
        RuleNotRemovableError: See `data_platform_repo.remove_rule`.
    """
    if plan.rule_action == "none":
        return
    others = [verified_of(other) for other in _pull_request_mates(row)]
    if not data_platform_repo.remove_rule(repo, row.ticket_id, verified_of(row), others) and plan.rule_action == "remove":
        log.info("Nothing of access request %s is on the ticket's branch: an earlier attempt took it off, or the branch is gone", row.id)


def _refresh_pull_request(repo: DataPlatformRepo, row: AccessRequest, pr_number: int) -> None:
    """Rewrite the title, body and (for a service principal) the snapshot of a pull request that stays open for the other requests on it."""
    snapshot = format_service_principals_snapshot(service_principals.list_service_principals()) if row.principal_type == "Service principals" else None
    members = [(verified_of(r), r.requester_id) for r in _pull_request_mates(row)]
    title, body = data_platform_repo.pull_request_text(row.ticket_id, members, data_platform_repo.base_rule_emails(repo))
    data_platform_repo.refresh_pull_request(repo, row.ticket_id, pr_number, snapshot, row.user_email, title, body)
