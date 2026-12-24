"""Comparing a data access request with its Linear ticket: what the model reads, the codes it may answer with and the lines the reviewer sees.

The ticket is text others wrote. None of it is ever shown: the model's answer is reduced to known codes, and every line is written here. Pure, no I/O.
"""
import json
from dataclasses import dataclass, field

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError

_SHARED_FIELDS = ("filter_column", "allowed_value", "scope_column", "scope_value", "principal_type", "groups", "tags")


@dataclass(frozen=True)
class TicketReview:
    """The lines about the ticket itself, and per email the lines of its comparison. No email has lines when no comparison was made."""

    lines: list[str] = field(default_factory=list)
    notes: dict[str, list[str]] = field(default_factory=dict)


def ticket_instructions(skill_body: str) -> str:
    """The system message of the comparison: the text of the skill's ```ticket-instructions block.

    Raises:
        CheckUnavailableError: There is no such block, or it is empty.
    """
    block = AccessControlConfigs.TICKET_INSTRUCTIONS_FENCE.search(skill_body)
    if not block or not block.group(1).strip():
        raise CheckUnavailableError("the review skill has no ticket instructions")
    return block.group(1).strip()


def build_ticket_input(issue: dict, fields: dict, emails: list[str]) -> str:
    """The JSON the model compares: the ticket's title, description and status, and what the form asked for."""
    return json.dumps(
        {
            "ticket": {key: _cut(str(issue.get(key) or "")) for key in ("title", "description", "status")},
            "request": {"user_emails": emails, **{key: fields.get(key) or "" for key in _SHARED_FIELDS}},
        }
    )


def _cut(text: str) -> str:
    """The text within the limit, marked when something was left off, so that its absence is not read as a difference."""
    limit = AccessControlConfigs.TICKET_TEXT_MAX
    return text if len(text) <= limit else text[:limit] + AccessControlConfigs.TICKET_TEXT_CUT


def parse_ticket_answer(answer: object, emails: list[str]) -> dict[str, list[str]]:
    """The lines of every requested email from the model's answer. Only known codes become lines, and the codes of several entries for one email
    are added up. An email with no entry, or with anything else in one, also says "could not check", and never "no mismatch".

    Raises:
        CheckUnavailableError: The answer is not the `{"reviews": [{"user_email", "mismatches"}]}` shape.
    """
    reviews = answer.get("reviews") if isinstance(answer, dict) else None
    if not isinstance(reviews, list):
        raise CheckUnavailableError("the ticket review answer has no `reviews` list")
    found: dict[str, set[str]] = {}
    unreadable: set[str] = set()
    for review in reviews:
        if not isinstance(review, dict):
            continue
        email = str(review.get("user_email") or "").strip().lower()
        codes = review.get("mismatches")
        known = {code for code in codes if isinstance(code, str) and code in AccessControlConfigs.TICKET_MISMATCHES} if isinstance(codes, list) else set()
        found.setdefault(email, set()).update(known)
        if not isinstance(codes, list) or any(code not in AccessControlConfigs.TICKET_MISMATCHES for code in map(str, codes)):
            unreadable.add(email)
    return {email: _comparison_lines(found.get(email), email in unreadable) for email in emails}


def _comparison_lines(codes: set[str] | None, unreadable: bool) -> list[str]:
    if codes is None:
        return [AccessControlConfigs.TICKET_UNCHECKED]
    lines = [AccessControlConfigs.NOTE_TICKET_MISMATCH.format(mismatch=text) for code, text in AccessControlConfigs.TICKET_MISMATCHES.items() if code in codes]
    if unreadable:
        return [*lines, AccessControlConfigs.TICKET_UNCHECKED]
    return lines or [AccessControlConfigs.NOTE_TICKET_MATCH]


def issue_lines(issue: dict) -> list[str]:
    """The link to the ticket, cut after the identifier: Linear may append the title to it."""
    url = AccessControlConfigs.TICKET_URL_PATTERN.match(str(issue.get("url")))
    if not url:
        return []
    return [AccessControlConfigs.TICKET_LINK.format(link=f"<{url.group(0)}|{url.group(0).rsplit('/', 1)[-1]}>")]
