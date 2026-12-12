from unittest.mock import patch

import pytest

from domain.skills.models import AgentSkill
from service.skills import loader
from service.skills.router import SkillSelection

SKILL = AgentSkill(name="core", filename="01_core.md", body="from db", always=True)


def test_reads_skills_from_supabase():
    with patch("service.skills.loader.agent_skills", autospec=True) as table:
        table.get_all.return_value = [SKILL]

        assert loader.load_all_skills() == [SKILL]


def test_an_empty_table_fails_instead_of_running_the_agent_without_instructions():
    with patch("service.skills.loader.agent_skills", autospec=True) as table, pytest.raises(RuntimeError, match="make skills-sync"):
        table.get_all.return_value = []
        loader.load_all_skills()


def test_a_supabase_error_propagates():
    with patch("service.skills.loader.agent_skills", autospec=True) as table, pytest.raises(ConnectionError):
        table.get_all.side_effect = ConnectionError("down")
        loader.load_all_skills()


def _skills():
    return [
        AgentSkill(name="core", filename="01_core.md", body="CORE", always=True),
        AgentSkill(name="formatting", filename="08_formatting.md", body="FORMAT", always=True),
        AgentSkill(name="metadata", filename="03_metadata.md", body="META", description="d"),
        AgentSkill(name="jobs", filename="04_jobs.md", body="JOBS", description="d"),
    ]


def test_the_system_prompt_reports_the_skills_it_was_built_from():
    with (
        patch("service.skills.loader.agent_skills", autospec=True) as table,
        patch("service.skills.loader.select_skills", autospec=True, return_value=SkillSelection({"metadata"})),
    ):
        table.get_all.return_value = _skills()

        prompt = loader.load_system_prompt("which tables?", skills={"metadata", "jobs"})

    assert (prompt.routed, prompt.always) == (("metadata",), ("core", "formatting"))
    assert "CORE" in prompt.text and "META" in prompt.text and "JOBS" not in prompt.text


def test_the_system_prompt_reports_no_routed_skill_when_the_router_picks_none():
    with (
        patch("service.skills.loader.agent_skills", autospec=True) as table,
        patch("service.skills.loader.select_skills", autospec=True, return_value=SkillSelection(set())),
    ):
        table.get_all.return_value = _skills()

        prompt = loader.load_system_prompt("hello", skills={"metadata", "jobs"})

    assert prompt.routed == ()
    assert prompt.always == ("core", "formatting")


def test_skills_loaded_by_the_router_fallback_are_not_reported_as_routed():
    with (
        patch("service.skills.loader.agent_skills", autospec=True) as table,
        patch("service.skills.loader.select_skills", autospec=True, return_value=SkillSelection({"metadata", "jobs"}, from_fallback=True)),
    ):
        table.get_all.return_value = _skills()

        prompt = loader.load_system_prompt("hello", skills={"metadata", "jobs"})

    assert prompt.routed == ()
    assert "META" in prompt.text and "JOBS" in prompt.text


def test_a_skill_the_bot_does_not_enable_is_not_reported_as_routed():
    with (
        patch("service.skills.loader.agent_skills", autospec=True) as table,
        patch("service.skills.loader.select_skills", autospec=True, return_value=SkillSelection({"metadata", "jobs"})),
    ):
        table.get_all.return_value = _skills()

        prompt = loader.load_system_prompt("q", skills=frozenset({"jobs"}))

    assert prompt.routed == ("jobs",)


def test_the_router_is_offered_only_the_skills_in_the_bots_list():
    with (
        patch("service.skills.loader.agent_skills", autospec=True) as table,
        patch("service.skills.loader.select_skills", autospec=True, return_value=SkillSelection({"jobs"})) as router,
    ):
        table.get_all.return_value = _skills()

        loader.load_system_prompt("q", skills=frozenset({"jobs"}))

    assert [skill.name for skill in router.call_args.args[1]] == ["jobs"]


def test_a_bot_with_an_empty_list_gets_the_always_loaded_skills_and_no_routed_one_without_a_router_call():
    with patch("service.skills.loader.agent_skills", autospec=True) as table, patch("service.skills.router.openai_client", autospec=True) as model:
        table.get_all.return_value = _skills()

        prompt = loader.load_system_prompt("which tables?", skills=frozenset())

    assert (prompt.routed, prompt.always) == ((), ("core", "formatting"))
    assert "CORE" in prompt.text and "META" not in prompt.text and "JOBS" not in prompt.text
    model.chat_completion.assert_not_called()


def test_a_name_in_the_list_that_matches_no_skill_is_ignored():
    with (
        patch("service.skills.loader.agent_skills", autospec=True) as table,
        patch("service.skills.loader.select_skills", autospec=True, return_value=SkillSelection({"jobs"})) as router,
    ):
        table.get_all.return_value = _skills()

        loader.load_system_prompt("q", skills=frozenset({"jobs", "gone"}))

    assert [skill.name for skill in router.call_args.args[1]] == ["jobs"]


def test_the_always_loaded_skills_load_whatever_the_list_holds():
    with (
        patch("service.skills.loader.agent_skills", autospec=True) as table,
        patch("service.skills.loader.select_skills", autospec=True, return_value=SkillSelection(set())),
    ):
        table.get_all.return_value = _skills()

        prompt = loader.load_system_prompt("q", skills=frozenset({"jobs"}))

    assert prompt.always == ("core", "formatting")
