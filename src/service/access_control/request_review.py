"""The model's review of a submission's requests: what looks abnormal or incorrect next to the existing rules and the synced reference data."""
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.request_review import build_review_input, parse_review, review_instructions
from infra.clients import access_control_lookups, openai_access_review


def review_requests(fields: dict, emails: list[str], rules: list[dict], location_rows: list[dict], tag_rows: list[dict]) -> dict[str, list[str]]:
    """The review notes of each email the model reviewed. What to look for is the text of the `access-request-review` skill, read on every use,
    so changing it is a skills sync, not a deploy.

    Raises:
        CheckUnavailableError: The skill is missing or unusable, or the model failed, timed out or gave an answer of the wrong shape.
    """
    instructions = review_instructions(access_control_lookups.review_skill_body(AccessControlConfigs.NOTE_CHECK_TIMEOUT_SECONDS))
    answer = openai_access_review.review_answer(instructions, build_review_input(fields, emails, rules, location_rows, tag_rows))
    return parse_review(answer, emails)
