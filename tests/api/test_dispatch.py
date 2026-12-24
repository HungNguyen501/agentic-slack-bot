from unittest.mock import create_autospec, patch

import pytest

from api import dispatch
from domain.agent.tools import ToolPolicy, UnattendedRun, get_agent_tools
from domain.bots.models import BotConfig
from domain.schedules.ports import ScheduleRepository
from service.access_control.request_form import DataAccessFormService
from service.bots.settings import BotSettingsService
from service.channel_analysis.service import ChannelAnalysisService
from service.characters import CharacterService
from service.dataset_sync import DatasetSyncService

BOT = BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret")
SERVICES = dispatch.ToolServices(
    schedules=create_autospec(ScheduleRepository),
    dataset_sync=create_autospec(DatasetSyncService),
    characters=create_autospec(CharacterService),
    channel_analysis=create_autospec(ChannelAnalysisService),
    bot_settings=create_autospec(BotSettingsService),
    data_access=create_autospec(DataAccessFormService),
)


def call(name, user_id, admin_users=frozenset({"UADMIN"})):
    return dispatch.dispatch_tool(name, {"scope": "channel"}, user_id, admin_users, BOT, "C1", "1.0", SERVICES)


def test_schedule_pr_reminder_is_admin_only():
    with patch("api.dispatch.dispatch_pr_reminder_tool", autospec=True) as handler:
        reply = call("schedule_pr_reminder", "UOTHER")

    assert reply == "You are not authorized to manage schedules."
    handler.assert_not_called()


def test_schedule_pr_reminder_goes_to_the_pr_reminder_handler_for_admins():
    with (
        patch("api.dispatch.dispatch_pr_reminder_tool", autospec=True, return_value="ok") as handler,
        patch("api.dispatch.dispatch_schedule_tool", autospec=True) as schedule_handler,
    ):
        reply = call("schedule_pr_reminder", "UADMIN")

    assert reply == "ok"
    handler.assert_called_once_with("schedule_pr_reminder", {"scope": "channel"}, "UADMIN", "C1", "1.0", BOT, SERVICES.characters)
    schedule_handler.assert_not_called()


@pytest.mark.parametrize("user_id", ["UADMIN", "UOTHER"])
def test_check_pr_approvals_is_open_to_everyone(user_id):
    with patch("api.dispatch.dispatch_pr_reminder_tool", autospec=True, return_value="ok") as handler:
        reply = call("check_pr_approvals", user_id)

    assert reply == "ok"
    handler.assert_called_once_with("check_pr_approvals", {"scope": "channel"}, user_id, "C1", "1.0", BOT, SERVICES.characters)


def test_the_other_schedule_tools_still_use_the_schedule_handler():
    with patch("api.dispatch.dispatch_schedule_tool", autospec=True, return_value="ok") as handler:
        reply = dispatch.dispatch_tool("remove_schedule", {"id": "s1"}, "UADMIN", frozenset({"UADMIN"}), BOT, "C1", "1.0", SERVICES)

    assert reply == "ok"
    handler.assert_called_once_with("remove_schedule", {"id": "s1"}, "bot-a", SERVICES.schedules, "UADMIN")


@pytest.mark.parametrize("name", ["list_synced_datasets", "sync_dataset", "schedule_dataset_sync"])
def test_dataset_sync_tools_are_admin_only(name):
    with patch("api.dispatch.dispatch_dataset_sync_tool", autospec=True) as handler:
        reply = call(name, "UOTHER")

    assert reply == "You are not authorized to manage dataset syncs."
    handler.assert_not_called()


def test_dataset_sync_tools_go_to_their_handler_for_admins():
    with patch("api.dispatch.dispatch_dataset_sync_tool", autospec=True, return_value="ok") as handler:
        reply = call("sync_dataset", "UADMIN")

    assert reply == "ok"
    handler.assert_called_once_with("sync_dataset", {"scope": "channel"}, "UADMIN", "C1", BOT, SERVICES.dataset_sync)


CHARACTER_TOOLS = ["list_characters", "add_character", "update_character", "remove_character"]


@pytest.mark.parametrize("name", CHARACTER_TOOLS)
def test_character_tools_are_admin_only(name):
    with patch("api.dispatch.dispatch_character_tool", autospec=True) as handler:
        reply = call(name, "UOTHER")

    assert reply == "You are not authorized to manage characters."
    handler.assert_not_called()


@pytest.mark.parametrize("name", CHARACTER_TOOLS)
def test_character_tools_go_to_the_character_handler_for_admins(name):
    with patch("api.dispatch.dispatch_character_tool", autospec=True, return_value="ok") as handler:
        reply = call(name, "UADMIN")

    assert reply == "ok"
    handler.assert_called_once_with(name, {"scope": "channel"}, SERVICES.characters)


BOT_SETTINGS_TOOLS = ["get_thinking_animation", "update_thinking_animation"]


@pytest.mark.parametrize("name", BOT_SETTINGS_TOOLS)
def test_bot_settings_tools_are_admin_only(name):
    with patch("api.dispatch.dispatch_bot_settings_tool", autospec=True) as handler:
        reply = call(name, "UOTHER")

    assert reply == "You are not authorized to change this bot's settings."
    handler.assert_not_called()


@pytest.mark.parametrize("name", BOT_SETTINGS_TOOLS)
def test_bot_settings_tools_go_to_their_handler_for_admins(name):
    with patch("api.dispatch.dispatch_bot_settings_tool", autospec=True, return_value="ok") as handler:
        reply = call(name, "UADMIN")

    assert reply == "ok"
    handler.assert_called_once_with(name, {"scope": "channel"}, "UADMIN", BOT, SERVICES.bot_settings)


def test_only_reading_the_thinking_animation_is_allowed_after_channel_content_was_read():
    assert "get_thinking_animation" in ToolPolicy.READ_ONLY_TOOLS
    assert "update_thinking_animation" not in ToolPolicy.READ_ONLY_TOOLS
    assert [dispatch.tool_category(name) for name in BOT_SETTINGS_TOOLS] == ["bot_settings"] * 2


CHANNEL_TOOLS = ["check_channel_access", "read_channel_messages", "read_channel_file", "analyze_channel"]


@pytest.mark.parametrize("name", CHANNEL_TOOLS)
def test_channel_tools_are_admin_only(name):
    with patch("api.dispatch.dispatch_channel_analysis_tool", autospec=True) as handler:
        reply = call(name, "UOTHER")

    assert reply == "You are not authorized to read channels for analysis."
    handler.assert_not_called()


@pytest.mark.parametrize("name", CHANNEL_TOOLS)
def test_channel_tools_go_to_their_handler_for_admins_with_the_requester(name):
    with patch("api.dispatch.dispatch_channel_analysis_tool", autospec=True, return_value="ok") as handler:
        reply = call(name, "UADMIN")

    assert reply == "ok"
    handler.assert_called_once_with(name, {"scope": "channel"}, "UADMIN", BOT, SERVICES.channel_analysis)


ADMINS = frozenset({"UADMIN"})
SCHEDULED = UnattendedRun(frozenset({"channel_analysis"}), "UADMIN")


def unattended_call(name, unattended, admins=ADMINS, args=None):
    return dispatch.dispatch_tool(name, args or {}, None, admins, BOT, "C1", "1.0", SERVICES, unattended)


def test_a_run_with_no_requester_is_refused_unless_it_is_allowed_the_category():
    with patch("api.dispatch.dispatch_channel_analysis_tool", autospec=True) as handler:
        reply = unattended_call("read_channel_messages", None)

    assert reply == "You are not authorized to read channels for analysis."
    handler.assert_not_called()


def test_a_scheduled_run_reads_channels_as_the_admin_it_runs_for():
    with patch("api.dispatch.dispatch_channel_analysis_tool", autospec=True, return_value="ok") as handler:
        reply = unattended_call("read_channel_messages", SCHEDULED)

    assert reply == "ok"
    handler.assert_called_once_with("read_channel_messages", {}, "UADMIN", BOT, SERVICES.channel_analysis)


def test_a_scheduled_run_whose_owner_is_no_longer_an_admin_is_refused_on_every_run():
    with patch("api.dispatch.dispatch_channel_analysis_tool", autospec=True) as handler:
        reply = unattended_call("read_channel_messages", SCHEDULED, admins=frozenset({"USOMEONEELSE"}))

    assert reply == "You are not authorized to read channels for analysis."
    handler.assert_not_called()


def test_a_scheduled_run_without_an_owner_may_not_read_channels():
    legacy = UnattendedRun(frozenset({"channel_analysis"}), None)
    with patch("api.dispatch.dispatch_channel_analysis_tool", autospec=True) as handler:
        reply = unattended_call("check_channel_access", legacy)

    assert "no recorded owner" in reply
    handler.assert_not_called()


def test_a_scheduled_runs_owner_does_not_open_the_other_admin_tools():
    with patch("api.dispatch.dispatch_schedule_tool", autospec=True) as handler:
        reply = unattended_call("remove_schedule", SCHEDULED, args={"id": "s1"})

    assert reply == "You are not authorized to manage schedules."
    handler.assert_not_called()


def test_a_requester_who_is_not_an_admin_gains_nothing_from_an_unattended_run_setting():
    reply = dispatch.dispatch_tool("read_channel_messages", {}, "UOTHER", ADMINS, BOT, "C1", "1.0", SERVICES, SCHEDULED)

    assert reply == "You are not authorized to read channels for analysis."


def test_every_tool_that_returns_what_a_channel_holds_narrows_the_run_afterwards():
    assert {"read_channel_messages", "read_channel_file", "analyze_channel"} == ToolPolicy.UNTRUSTED_CONTENT_TOOLS
    assert ToolPolicy.UNTRUSTED_CONTENT_TOOLS <= ToolPolicy.READ_ONLY_TOOLS


def test_after_channel_content_was_read_only_read_only_tools_are_offered():
    every = {tool["name"] for tool in get_agent_tools()}
    read_only = {tool["name"] for tool in get_agent_tools(read_only=True)}

    writes = {"remove_schedule", "add_character", "schedule_pr_reminder", "check_pr_approvals", "request_data_access"}
    assert writes <= every - read_only
    assert "execute_query" in every - read_only
    assert read_only == ToolPolicy.READ_ONLY_TOOLS
    assert every >= ToolPolicy.READ_ONLY_TOOLS


def test_mcp_tools_are_admin_only_and_scoped_to_the_bot():
    with patch("api.dispatch.dispatch_mcp_tool", autospec=True, return_value="ok") as handler:
        refused = dispatch.dispatch_tool("list_mcp_connections", {}, "UOTHER", frozenset({"UADMIN"}), BOT, "C1", "1.0", SERVICES)
        allowed = dispatch.dispatch_tool("list_mcp_connections", {}, "UADMIN", frozenset({"UADMIN"}), BOT, "C1", "1.0", SERVICES)

    assert "not authorized" in refused
    assert allowed == "ok"
    handler.assert_called_once_with("list_mcp_connections", BOT.bot_id)


def test_linear_tools_go_to_the_service_which_checks_the_grant_and_never_for_a_scheduled_run():
    with patch("api.dispatch.mcp_tools", autospec=True) as tools:
        tools.call.return_value = "ENG-1"
        asked = dispatch.dispatch_tool("linear__get_issue", {"id": "ENG-1"}, "U1", frozenset(), BOT, "C1", "1.0", SERVICES, linear_connection_ids={"eng": "c-1"})
        scheduled = dispatch.dispatch_tool("linear__get_issue", {}, None, frozenset(), BOT, "C1", "1.0", SERVICES)

    assert asked == "ENG-1"
    assert "can't use Linear" in scheduled
    tools.call.assert_called_once_with(BOT.bot_id, frozenset(), "U1", "C1", "1.0", "linear__get_issue", {"id": "ENG-1"}, {"eng": "c-1"})
