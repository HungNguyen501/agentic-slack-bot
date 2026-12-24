from unittest.mock import patch

import pytest

from domain.bots.errors import BotSkillsError
from domain.bots.skills import BotSummary, SkillsAdded
from domain.skills.models import AgentSkill
from worker import bot_admin


@pytest.fixture
def skills():
    with patch("worker.bot_admin.skills", autospec=True) as service:
        yield service


def test_the_bots_are_listed_with_their_skills(skills, capsys):
    skills.list_bots.return_value = [BotSummary("bot-a", True, frozenset({"jobs", "access"}), frozenset({"U1"}))]

    assert bot_admin.main(["bots"]) == 0

    assert "bot-a\tactive\tadmins=U1\tskills=access,jobs" in capsys.readouterr().out


def test_the_skills_are_listed_as_always_or_routed(skills, capsys):
    skills.list_skills.return_value = [AgentSkill("core", "01.md", "b", always=True), AgentSkill("linear", "20.md", "b", description="Use when")]

    assert bot_admin.main(["skills"]) == 0

    assert capsys.readouterr().out == "core\talways\t\nlinear\trouted\tUse when\n"


def test_the_named_skills_are_added(skills, capsys):
    skills.add_skills.return_value = SkillsAdded(("linear",), (), (), ("linear",))

    assert bot_admin.main(["add-skills", "--bot=bot-a", "--skills= linear , jobs,"]) == 0

    skills.add_skills.assert_called_once_with("bot-a", ("linear", "jobs"))
    assert "Added to bot-a: linear." in capsys.readouterr().out


def test_a_refusal_is_printed_and_fails_the_command(skills, capsys):
    skills.add_skills.side_effect = BotSkillsError("No bot has the id 'x'.")

    assert bot_admin.main(["add-skills", "--bot=x", "--skills=linear"]) == 1

    assert "No bot has the id" in capsys.readouterr().err
