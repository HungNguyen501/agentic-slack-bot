import json
from unittest.mock import patch

import pytest

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError
from service.access_control.request_review import review_requests

SKILL_BODY = "notes for editors\n---\nBe a careful reviewer.\n"
FIELDS = {"filter_column": "location", "allowed_value": "Nowhere", "scope_column": "company_key", "scope_value": "acme_com"}


def test_review_sends_the_skills_instructions_and_the_facts_and_returns_the_notes():
    answer = {"reviews": [{"user_email": "jane@example.com", "notes": ["`Nowhere` is not a location of `acme_com`"]}]}
    with (
        patch("service.access_control.request_review.access_control_lookups.review_skill_body", autospec=True, return_value=SKILL_BODY) as skill,
        patch("service.access_control.request_review.openai_access_review.review_answer", autospec=True, return_value=answer) as model,
    ):
        notes = review_requests(FIELDS, ["jane@example.com"], [], [{"company_key": "acme_com", "location": "Denver", "location_market": "CO"}], [])

    skill.assert_called_once_with(AccessControlConfigs.NOTE_CHECK_TIMEOUT_SECONDS)
    instructions, request_json = model.call_args.args
    assert instructions == "Be a careful reviewer."
    assert json.loads(request_json)["company"]["locations"] == ["Denver"]
    assert notes == {"jane@example.com": ["`Nowhere` is not a location of `acme_com`"]}


def test_review_is_unavailable_when_the_model_answers_in_the_wrong_shape():
    with (
        patch("service.access_control.request_review.access_control_lookups.review_skill_body", autospec=True, return_value=SKILL_BODY),
        patch("service.access_control.request_review.openai_access_review.review_answer", autospec=True, return_value={"nothing": 1}),
        pytest.raises(CheckUnavailableError),
    ):
        review_requests(FIELDS, ["jane@example.com"], [], [], [])


def test_review_is_unavailable_when_the_skill_has_no_instructions():
    with (
        patch("service.access_control.request_review.access_control_lookups.review_skill_body", autospec=True, return_value="no separator"),
        pytest.raises(CheckUnavailableError, match="no instructions"),
    ):
        review_requests(FIELDS, ["jane@example.com"], [], [], [])
