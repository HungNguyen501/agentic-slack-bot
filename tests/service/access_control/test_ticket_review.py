import time
from unittest.mock import patch

import pytest

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError
from domain.access_control.ticket_review import TicketReview
from domain.bots.models import BotConfig
from domain.mcp.errors import McpError
from service.access_control import ticket_review
from service.mcp.tools import IssueRead

BOT = BotConfig(bot_id="bot-a", bot_token="t", signing_secret="s")
ISSUE = {"title": "Access", "description": "Secret plan", "status": "Todo", "url": "https://linear.app/acme/issue/CENG-1/access"}
SKILL = "```ticket-instructions\nCompare.\n```"
LINK = "Ticket: <https://linear.app/acme/issue/CENG-1|CENG-1>"


@pytest.fixture
def world():
    with (
        patch("service.access_control.ticket_review.access_control_lookups.skill_body", autospec=True, return_value=SKILL) as skill,
        patch("service.access_control.ticket_review.tools.read_issue", autospec=True, return_value=IssueRead(True, True, ISSUE)) as read,
        patch("service.access_control.ticket_review.openai_access_review.review_answer", autospec=True) as model,
    ):
        model.return_value = {"reviews": [{"user_email": "jane@example.com", "mismatches": ["person"]}]}
        yield {"skill": skill, "read": read, "model": model}


def review(ticket_id: str = "CENG-1", deadline: float | None = None) -> TicketReview:
    deadline = time.monotonic() + 60 if deadline is None else deadline
    return ticket_review.review_ticket(BOT, "C1", "1.0", "U1", ticket_id, {}, ["jane@example.com"], deadline)


def test_the_ticket_is_read_for_the_requester_in_the_channel_and_compared(world):
    assert review() == TicketReview([LINK], {"jane@example.com": [":ticket: the ticket does not name this person"]})

    assert world["read"].call_args.args[:6] == ("bot-a", frozenset(), "U1", "C1", "1.0", "CENG-1")


def test_no_ticket_text_reaches_the_lines(world):
    result = review()

    assert "Secret plan" not in str(result)


@pytest.mark.parametrize(
    "read, line",
    [
        (IssueRead(True, False, None), AccessControlConfigs.TICKET_NOT_ADMITTED),
        (IssueRead(True, True, None), AccessControlConfigs.TICKET_NOT_FOUND),
    ],
)
def test_a_ticket_that_is_not_read_says_why(world, read, line):
    world["read"].return_value = read

    assert review() == TicketReview([line.format(ticket="CENG-1")])
    world["model"].assert_not_called()


def test_a_bot_without_a_linear_grant_says_nothing(world):
    world["read"].return_value = IssueRead(False, False, None)

    assert review() == TicketReview()
    world["skill"].assert_not_called()


def test_a_linear_failure_is_reported_as_unchecked(world):
    world["read"].side_effect = McpError("down")

    assert review() == TicketReview([AccessControlConfigs.TICKET_UNCHECKED])


def test_a_model_failure_keeps_the_link(world):
    world["model"].side_effect = CheckUnavailableError("timeout")

    assert review() == TicketReview([LINK, AccessControlConfigs.TICKET_UNCHECKED])


def test_nothing_is_read_once_the_deadline_has_passed(world):
    assert review(deadline=time.monotonic()) == TicketReview([AccessControlConfigs.TICKET_UNCHECKED])
    world["skill"].assert_not_called()
    world["read"].assert_not_called()


def test_a_ticket_id_that_is_not_a_linear_id_is_ignored(world):
    assert review("CENG") == TicketReview()
    world["skill"].assert_not_called()
