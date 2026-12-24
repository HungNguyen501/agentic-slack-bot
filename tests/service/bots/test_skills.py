from unittest.mock import patch

import pytest

from domain.bots.errors import BotSkillsError
from domain.bots.skills import BotSummary
from domain.skills.models import AgentSkill
from service.bots import skills

STORED = [
    AgentSkill("core", "01.md", "b", always=True),
    AgentSkill("jobs", "04.md", "b"),
    AgentSkill("linear", "20.md", "b"),
    AgentSkill("data-platform-repo", "18.md", "b"),
]


@pytest.fixture
def stores():
    with patch("service.bots.skills.agent_skills", autospec=True) as agent_skills, patch("service.bots.skills.bots", autospec=True) as bots:
        agent_skills.get_all.return_value = STORED
        bots.list_summaries.return_value = [BotSummary("bot-a", True, frozenset({"jobs"}), frozenset())]
        bots.add_skills.return_value = frozenset({"jobs", "linear"})
        yield bots


def test_adding_reports_what_was_new_listed_already_and_loaded_anyway(stores):
    result = skills.add_skills("bot-a", ("linear", "jobs", "core", "linear"))

    stores.add_skills.assert_called_once_with("bot-a", ["linear", "jobs"])
    assert (result.added, result.already, result.always_loaded, result.skills) == (("linear",), ("jobs",), ("core",), ("jobs", "linear"))


@pytest.mark.parametrize(
    "bot_id, names, message",
    [
        ("bot-a", (), "at least one"),
        ("bot-a", ("linear", "nope"), "Not in the skills table: nope"),
        ("bot-a", ("data-platform-repo",), "Read by the code"),
        ("bot-b", ("linear",), "No bot has the id"),
    ],
)
def test_a_bad_request_changes_nothing(stores, bot_id, names, message):
    with pytest.raises(BotSkillsError, match=message):
        skills.add_skills(bot_id, names)

    stores.add_skills.assert_not_called()
