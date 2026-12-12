import json
from unittest.mock import patch

import pytest

from domain.skills.models import AgentSkill
from service.skills.router import SkillSelection, _parse_selection, select_skills

SELECTABLE = [
    AgentSkill(name="metadata", filename="03_metadata.md", body="b", description="catalogs and tables"),
    AgentSkill(name="jobs", filename="04_jobs.md", body="b", description="job runs"),
]
ALL_NAMES = {"metadata", "jobs"}


@pytest.mark.parametrize(
    "reply, expected",
    [
        ({"skills": ["Metadata "]}, {"metadata"}),
        ({"skills": ["jobs", "unknown"]}, {"jobs"}),
        ({"skills": ["jobs", 3, None]}, {"jobs"}),
    ],
    ids=["normalizes-case-and-space", "drops-unknown-names", "drops-non-strings"],
)
def test_parse_selection_keeps_only_available_names(reply, expected):
    assert _parse_selection(json.dumps(reply), ALL_NAMES) == expected


@pytest.mark.parametrize(
    "reply",
    [{"skills": "metadata"}, {"skills": ["unknown"]}, {"other": 1}, ["metadata"]],
    ids=["string-not-list", "only-unknown", "missing-key", "not-an-object"],
)
def test_parse_selection_returns_none_for_unusable_reply(reply):
    assert _parse_selection(json.dumps(reply), ALL_NAMES) is None


def test_parse_selection_keeps_an_empty_list_as_no_skill():
    assert _parse_selection('{"skills": []}', ALL_NAMES) == set()


@pytest.mark.parametrize(
    "reply",
    [{"skills": "metadata"}, {"skills": ["unknown"]}],
    ids=["string-not-list", "only-unknown"],
)
def test_select_skills_falls_back_to_all_when_reply_names_no_valid_skill(reply):
    with patch("service.skills.router.openai_client.chat_completion", autospec=True, return_value=json.dumps(reply)):
        assert select_skills("q", SELECTABLE) == SkillSelection(ALL_NAMES, from_fallback=True)


def test_select_skills_falls_back_to_all_when_router_call_fails():
    with patch("service.skills.router.openai_client.chat_completion", autospec=True, side_effect=RuntimeError("boom")):
        assert select_skills("q", SELECTABLE) == SkillSelection(ALL_NAMES, from_fallback=True)


def test_select_skills_returns_the_routed_subset():
    with patch("service.skills.router.openai_client.chat_completion", autospec=True, return_value='{"skills": ["jobs"]}'):
        assert select_skills("q", SELECTABLE) == SkillSelection({"jobs"})


def test_select_skills_returns_no_skill_for_an_empty_reply_without_falling_back():
    with patch("service.skills.router.openai_client.chat_completion", autospec=True, return_value='{"skills": []}'):
        assert select_skills("hello", SELECTABLE) == SkillSelection(set())


def test_select_skills_returns_empty_without_calling_router_when_nothing_selectable():
    with patch("service.skills.router.openai_client.chat_completion", autospec=True) as router:
        assert select_skills("q", []) == SkillSelection(set())

    router.assert_not_called()
