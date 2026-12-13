"""What cancelling an approved data access request does: decided from facts the use case reads, shared by the preview and the action."""
import re
from dataclasses import dataclass

from domain.access_control.configs import AccessControlConfigs

_PULL_REQUEST_URL = re.compile(r"/pull/(\d+)")


@dataclass(frozen=True)
class CancelPlan:
    """The steps of a cancel.

    Args:
        pr_state: "open" or "closed" (a pull request closed without merging); merged ones are refused before a plan is made.
        pr_number: The pull request's number, None when the request records no pull request.
        close_pull_request: No other approved request is on the ticket, so the pull request is closed (when open) and its branch deleted.
        deactivate_principal: The service principal is deactivated.
        principal_note: Why the principal is deactivated or kept, in words; empty when the request has no service principal.
    """

    pr_state: str
    pr_number: int | None
    close_pull_request: bool
    deactivate_principal: bool
    principal_note: str


def pull_request_number(pr_url: str | None) -> int | None:
    """The number in a pull request's html url (`.../pull/287`), or None."""
    match = _PULL_REQUEST_URL.search(pr_url or "")
    return int(match.group(1)) if match else None


def plan_cancel(
    *,
    principal_type: str,
    principal_name: str,
    pr_url: str | None,
    pr_state: str,
    other_ids_on_ticket: list[str],
    other_ids_same_email: list[str],
    provisioned: bool,
    principal_id: str | None,
) -> CancelPlan:
    """Decide what a cancel does.

    Args:
        principal_type: The request's principal type; only "Service principals" has a principal to deactivate.
        principal_name: The principal's display name, for the wording.
        pr_url: The pull request recorded on the request.
        pr_state: "open" or "closed".
        other_ids_on_ticket: Ids of the other approved requests on the same ticket (they share the pull request).
        other_ids_same_email: Ids of the other approved requests for the same email, on any ticket.
        provisioned: Whether this request's approval created the principal or reactivated it.
        principal_id: The workspace id recorded on the request; without it there is nothing to deactivate.
    """
    has_principal = principal_type == "Service principals"
    if not has_principal:
        note = ""
    elif not provisioned:
        note = AccessControlConfigs.CANCEL_PRINCIPAL_KEEP_NOT_PROVISIONED.format(name=principal_name)
    elif not principal_id:
        note = AccessControlConfigs.CANCEL_PRINCIPAL_KEEP_NO_ID.format(name=principal_name)
    elif other_ids_same_email:
        note = AccessControlConfigs.CANCEL_PRINCIPAL_KEEP_NEEDED.format(name=principal_name, ids=", ".join(f"`{i}`" for i in other_ids_same_email))
    else:
        note = AccessControlConfigs.CANCEL_PRINCIPAL_DEACTIVATE.format(name=principal_name)
    return CancelPlan(
        pr_state=pr_state,
        pr_number=pull_request_number(pr_url),
        close_pull_request=not other_ids_on_ticket,
        deactivate_principal=has_principal and provisioned and bool(principal_id) and not other_ids_same_email,
        principal_note=note,
    )


def describe_steps(plan: CancelPlan, pr_url: str | None) -> list[str]:
    """The plan as the lines a reviewer reads (the preview says "would ...", the confirmation lists what was done in the same words)."""
    if plan.pr_number is None:
        pr_line = AccessControlConfigs.CANCEL_PR_UNKNOWN
    elif plan.pr_state == "closed":
        template = AccessControlConfigs.CANCEL_PR_CLOSED_ALREADY if plan.close_pull_request else AccessControlConfigs.CANCEL_PR_CLOSED_KEEP
        pr_line = template.format(pr_url=pr_url)
    else:
        template = AccessControlConfigs.CANCEL_PR_CLOSE if plan.close_pull_request else AccessControlConfigs.CANCEL_PR_REFRESH
        pr_line = template.format(pr_url=pr_url)
    return [pr_line, *([plan.principal_note] if plan.principal_note else [])]
