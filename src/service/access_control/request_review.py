"""The model's review of a submission's requests: what looks abnormal or incorrect next to the existing rules and the synced reference data."""
import time

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.request_review import build_review_input, parse_review, remaining_budget, review_instructions
from infra.clients import access_control_lookups, openai_access_review


def review_requests(
    fields: dict, emails: list[str], rules: list[dict], location_rows: list[dict], tag_rows: list[dict], deadline: float
) -> dict[str, list[str]]:
    """The review notes of each email the model reviewed. What to look for is the text of the `access-request-review` skill, read on every use,
    so changing it is a skills sync, not a deploy.

    Args:
        deadline: The `time.monotonic()` value by which the notes must be done; the skill read and the model call each get what is left of it,
            up to their own limits.

    Raises:
        CheckUnavailableError: The skill is missing or unusable, the model failed, timed out or gave an answer of the wrong shape, or the
            deadline left no time.
    """
    skill = access_control_lookups.skill_body(
        AccessControlConfigs.REVIEW_SKILL, remaining_budget(deadline, time.monotonic(), AccessControlConfigs.NOTE_CHECK_TIMEOUT_SECONDS)
    )
    request_json = build_review_input(fields, emails, rules, location_rows, tag_rows)
    timeout = remaining_budget(deadline, time.monotonic(), AccessControlConfigs.REVIEW_TIMEOUT_SECONDS)
    return parse_review(openai_access_review.review_answer(review_instructions(skill), request_json, timeout), emails)
