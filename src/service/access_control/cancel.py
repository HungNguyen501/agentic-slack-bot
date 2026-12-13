"""Cancelling an approved data access request (RFC-010): a preview that changes nothing, then the steps, each safe to repeat.

Like approve and reject, this bypasses the LLM agent loop (see `review.py`): a destructive change to access is exact-keyword control flow.
"""
import logging

from domain.access_control.access_control_rules import format_rules_entry, format_service_principals_snapshot
from domain.access_control.cancel_plan import CancelPlan, describe_steps, plan_cancel, pull_request_number
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.repo_settings import DataPlatformRepo
from domain.bots.models import BotConfig
from infra.db.access_requests import AccessRequest, cancel_access_request, get_access_request, list_approved_access_requests, list_approved_by_email
from service.access_control import data_platform_repo, service_principals
from service.access_control.verified import to_verified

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
    checked = _check(bot, thread_ts, user_id, request_id)
    if isinstance(checked, str):
        return checked
    row, plan, repo = checked

    if plan.pr_state == "open":
        _remove_rule(repo, row)
    if plan.deactivate_principal:
        service_principals.deactivate_service_principal(row.service_principal_id)
    _close_or_refresh(repo, row, plan)

    if not cancel_access_request(row.id, user_id):
        return AccessControlConfigs.CANCEL_ALREADY_DONE.format(id=row.id)
    log.info("Access request %s cancelled by %s (pr=%s deactivated=%s)", row.id, user_id, plan.pr_state, plan.deactivate_principal)
    steps = "\n".join(f"• {line}" for line in describe_steps(plan, row.pr_url))
    return AccessControlConfigs.CANCEL_DONE.format(id=row.id, user=user_id, steps=steps)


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

    repo = data_platform_repo.repo_settings_or_refusal()
    if isinstance(repo, str):
        return repo

    pr_number = pull_request_number(row.pr_url)
    pr_state = data_platform_repo.pull_request_state(repo, pr_number) if pr_number is not None else "closed"
    if pr_state == "merged":
        return AccessControlConfigs.CANCEL_MERGED.format(id=row.id, pr_url=row.pr_url)

    plan = plan_cancel(
        principal_type=row.principal_type,
        principal_name=row.display_name,
        pr_url=row.pr_url,
        pr_state=pr_state,
        other_ids_on_ticket=[r.id for r in list_approved_access_requests(row.ticket_id) if r.id != row.id],
        other_ids_same_email=[r.id for r in list_approved_by_email(row.user_email, row.id)],
        provisioned=row.service_principal_provisioned,
        principal_id=row.service_principal_id,
    )
    return row, plan, repo


def _remove_rule(repo: DataPlatformRepo, row: AccessRequest) -> None:
    entry = format_rules_entry(to_verified(row, row.display_name, row.principal))
    if not data_platform_repo.remove_rule(repo, row.ticket_id, entry, row.user_email):
        log.warning("Rule of access request %s not found on the ticket's branch: already removed, or its text changed since the approval", row.id)


def _close_or_refresh(repo: DataPlatformRepo, row: AccessRequest, plan: CancelPlan) -> None:
    if plan.close_pull_request:
        data_platform_repo.discard_branch(repo, row.ticket_id, plan.pr_number, close_pull_request=plan.pr_state == "open")
        return
    if plan.pr_state != "open" or plan.pr_number is None:
        return
    snapshot = format_service_principals_snapshot(service_principals.list_service_principals()) if row.principal_type == "Service principals" else None
    members = [(to_verified(r, r.display_name, r.principal), r.requester_id) for r in list_approved_access_requests(row.ticket_id) if r.id != row.id]
    title, body = data_platform_repo.pull_request_text(repo, row.ticket_id, members)
    data_platform_repo.refresh_pull_request(repo, row.ticket_id, plan.pr_number, snapshot, row.user_email, title, body)
