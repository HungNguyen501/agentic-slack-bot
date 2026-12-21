"""What cancelling an approved data access request does: decided from facts the use case reads, shared by the preview and the action."""
import re
from dataclasses import dataclass

from domain.access_control.configs import AccessControlConfigs

_PULL_REQUEST_URL = re.compile(r"/pull/(\d+)")
_PULL_REQUEST_REPO = re.compile(r"github\.com/([^/]+)/([^/]+)/pull/\d+")


@dataclass(frozen=True)
class CancelPlan:
    """The steps of a cancel.

    Args:
        pr_state: "open", "closed" (a pull request closed without merging) or "merged" (only when the merged result does not hold the rule:
            one that does is refused before a plan is made).
        pr_number: The pull request's number, None when the request records no pull request.
        rule_action: "remove" (take what the request added off the ticket's branch), "keep" (everything it asked for is also granted by another
            request, or by the base branch) or "none" (there is no GitHub work: no recorded pull request, or a merged one).
        close_pull_request: No other approved request is on the ticket, so the pull request is closed (when open) and its branch deleted. Never
            set when the request records no pull request, or the pull request is merged: there is then no GitHub work.
        deactivate_principal: The service principal is deactivated.
        principal_note: Why the principal is deactivated or kept, in words; empty when the request has no service principal.
    """

    pr_state: str
    pr_number: int | None
    rule_action: str
    close_pull_request: bool
    deactivate_principal: bool
    principal_note: str


def pull_request_number(pr_url: str | None) -> int | None:
    """The number in a pull request's html url (`.../pull/287`), or None."""
    match = _PULL_REQUEST_URL.search(pr_url or "")
    return int(match.group(1)) if match else None


def pull_request_in_repo(pr_url: str | None, owner: str, name: str) -> bool:
    """Whether the pull request's url is in this repository. A url that names none (or no url) is not a mismatch: there is nothing to compare."""
    match = _PULL_REQUEST_REPO.search(pr_url or "")
    return match is None or (match.group(1), match.group(2)) == (owner, name)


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
    keep_rule: bool,
) -> CancelPlan:
    """Decide what a cancel does.

    Args:
        principal_type: The request's principal type; only "Service principals" has a principal to deactivate.
        principal_name: The principal's display name, for the wording.
        pr_url: The pull request recorded on the request.
        pr_state: "open", "closed" or "merged".
        other_ids_on_ticket: Ids of the other approved requests on the same ticket (they share the pull request).
        other_ids_same_email: Ids of the other approved requests for the same email, on any ticket.
        provisioned: Whether the bot created the principal or reactivated it, for this request or for another request for the same email
            (ownership belongs to the principal, so it does not matter which of the requests made it).
        principal_id: The workspace id recorded on the request; without it there is nothing to deactivate.
        keep_rule: Whether the rule must stay as it is: the base branch or another approved request on the ticket also grants everything this request asked for.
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
    pr_number = pull_request_number(pr_url)
    # Without a recorded pull request nothing says which branch is this request's, and a merged pull request's branch has nothing left to change.
    no_github_work = pr_number is None or pr_state == "merged"
    close_pull_request = not other_ids_on_ticket and not no_github_work
    # A rule that isn't kept comes off the branch before anything else is done to it, whatever its pull request's state: an open pull request that
    # is being closed never grants it meanwhile, a branch that stays (and can be reused by a later approval) no longer holds it, and a pull
    # request closed by hand could be reopened and merged while the cancel runs.
    rule_action = "none" if no_github_work else ("keep" if keep_rule else "remove")
    return CancelPlan(
        pr_state=pr_state,
        pr_number=pr_number,
        rule_action=rule_action,
        close_pull_request=close_pull_request,
        deactivate_principal=has_principal and provisioned and bool(principal_id) and not other_ids_same_email,
        principal_note=note,
    )


def describe_steps(plan: CancelPlan, pr_url: str | None) -> list[str]:
    """The plan as the lines a reviewer reads (the preview says "would ...", the confirmation lists what was done in the same words)."""
    rule_lines = {
        "remove": [AccessControlConfigs.CANCEL_RULE_REMOVE],
        "keep": [AccessControlConfigs.CANCEL_RULE_KEEP],
        "none": [],
    }[plan.rule_action]
    if plan.pr_number is None:
        pr_line = AccessControlConfigs.CANCEL_PR_UNKNOWN
    elif plan.pr_state == "merged":
        pr_line = AccessControlConfigs.CANCEL_PR_MERGED_WITHOUT_RULE.format(pr_url=pr_url)
    elif plan.pr_state == "closed":
        template = AccessControlConfigs.CANCEL_PR_CLOSED_ALREADY if plan.close_pull_request else AccessControlConfigs.CANCEL_PR_CLOSED_KEEP
        pr_line = template.format(pr_url=pr_url)
    else:
        template = AccessControlConfigs.CANCEL_PR_CLOSE if plan.close_pull_request else AccessControlConfigs.CANCEL_PR_REFRESH
        pr_line = template.format(pr_url=pr_url)
    return [*rule_lines, pr_line, *([plan.principal_note] if plan.principal_note else [])]
