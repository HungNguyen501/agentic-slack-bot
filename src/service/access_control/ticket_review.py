"""Reading the Linear ticket of a submitted data access request and comparing the request with it."""
import logging
import time
from collections.abc import Callable

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError
from domain.access_control.request_review import remaining_budget
from domain.access_control.ticket_ids import normalise_ticket_id
from domain.access_control.ticket_review import TicketReview, build_ticket_input, issue_lines, parse_ticket_answer, ticket_instructions
from domain.bots.models import BotConfig
from domain.mcp.errors import McpError
from infra.clients import access_control_lookups, openai_access_review
from service.mcp import tools

log = logging.getLogger("service.access_control.ticket_review")


def review_ticket(
    bot: BotConfig, channel: str, thread_ts: str, requester_id: str | None, ticket_id: str, fields: dict, emails: list[str], deadline: float
) -> TicketReview:
    """What the reviewer is told about the ticket typed on the form. Empty for a bot with no Linear grant. Never raises for a failed lookup.

    The ticket is read only if a grant of the bot admits the requester in this channel, because what is found is posted where they can see it.

    Args:
        deadline: The `time.monotonic()` value by which the notes must be done.
    """
    if not normalise_ticket_id(ticket_id):
        return TicketReview()

    def budget(limit: float) -> float:
        return remaining_budget(deadline, time.monotonic(), limit)

    issue = None
    try:
        read = access_control_lookups.within(
            budget(AccessControlConfigs.NOTE_CHECK_TIMEOUT_SECONDS),
            "Linear",
            lambda: tools.read_issue(bot.bot_id, bot.settings.admin_users, requester_id or "", channel, thread_ts, ticket_id),
        )
        issue = read.issue
        if issue is None:
            return _not_read(read, ticket_id)
        return _compare(issue, fields, emails, budget)
    except (CheckUnavailableError, McpError) as exc:
        log.warning("Could not check the Linear ticket for the reviewer notes: %s", exc)
        return TicketReview([*(issue_lines(issue) if issue else []), AccessControlConfigs.TICKET_UNCHECKED])


def _not_read(read: tools.IssueRead, ticket_id: str) -> TicketReview:
    if not read.granted:
        return TicketReview()
    line = AccessControlConfigs.TICKET_NOT_FOUND if read.admitted else AccessControlConfigs.TICKET_NOT_ADMITTED
    return TicketReview([line.format(ticket=ticket_id)])


def _compare(issue: dict, fields: dict, emails: list[str], budget: Callable[[float], float]) -> TicketReview:
    skill = access_control_lookups.skill_body(AccessControlConfigs.REVIEW_SKILL, budget(AccessControlConfigs.NOTE_CHECK_TIMEOUT_SECONDS))
    request_json = build_ticket_input(issue, fields, emails)
    answer = openai_access_review.review_answer(ticket_instructions(skill), request_json, budget(AccessControlConfigs.REVIEW_TIMEOUT_SECONDS))
    return TicketReview(issue_lines(issue), parse_ticket_answer(answer, emails))
