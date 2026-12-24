"""Per-call routing of the agent's tool calls to the feature handlers, behind the admin / channel category gates."""
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from api.access_control import dispatch_data_access_tool
from api.bots import dispatch_bot_settings_tool
from api.channel_analysis import dispatch_channel_analysis_tool
from api.characters import dispatch_character_tool
from api.dataset_sync import dispatch_dataset_sync_tool
from api.mcp import dispatch_mcp_tool
from api.pr_reminders import dispatch_pr_reminder_tool
from api.schedules import dispatch_schedule_tool
from domain.agent.tools import UnattendedRun, tool_category
from domain.bots.models import BotConfig
from domain.mcp.linear.configs import LinearConfigs
from domain.schedules.ports import ScheduleRepository
from service import databricks_tools
from service.access_control.request_form import DataAccessFormService
from service.bots.settings import BotSettingsService
from service.channel_analysis.service import ChannelAnalysisService
from service.characters import CharacterService
from service.dataset_sync import DatasetSyncService
from service.mcp import tools as mcp_tools


@dataclass(frozen=True)
class ToolServices:
    """The use cases and stores the tool handlers run on, built by the worker's composition root."""

    schedules: ScheduleRepository
    dataset_sync: DatasetSyncService
    characters: CharacterService
    channel_analysis: ChannelAnalysisService
    bot_settings: BotSettingsService
    data_access: DataAccessFormService


def dispatch_tool(
    name: str,
    args: dict,
    user_id: str | None,
    admin_users: frozenset[str],
    bot: BotConfig,
    channel: str,
    thread_ts: str,
    services: ToolServices,
    unattended: UnattendedRun | None = None,
    linear_connection_ids: Mapping[str, str] = MappingProxyType({}),
) -> str:
    """Route a single tool call to the correct handler, enforcing the per-bot admin whitelist.

    Args:
        name: Tool name as returned by the LLM.
        args: Parsed JSON arguments from the LLM tool call.
        user_id: Slack user ID of the requester.
        admin_users: Per-bot set of Slack user IDs allowed to manage schedules.
        bot: Per-bot config carrying bot_id, bot_token and the settings (admin_users, skills, thinking animation).
        channel: Slack channel ID the request was made in.
        thread_ts: Thread timestamp of the conversation.
        services: Use cases and stores for the tools that run on them.
        unattended: Set for a run with no requester (`user_id` None, a scheduled question): the only admin-only categories it may
            use, and the admin (`run_as`) whose access they run with. Every other admin-only category stays refused for it.
        linear_connection_ids: The connection name -> id the request was offered Linear tools for; a Linear call is held to it.

    Returns:
        String result to pass back to the LLM as the tool response.
    """
    if name == "execute_query":
        return databricks_tools.run_query(args.get("sql", ""))

    if name == "get_job_run_details":
        return databricks_tools.job_run_details(args.get("run_id", ""))

    if tool_category(name) == "schedule":
        if user_id not in admin_users:
            return "You are not authorized to manage schedules."
        if name == "schedule_pr_reminder":
            return dispatch_pr_reminder_tool(name, args, user_id, channel, thread_ts, bot, services.characters)
        return dispatch_schedule_tool(name, args, bot.bot_id, services.schedules, user_id)

    if tool_category(name) == "dataset_sync":
        if user_id not in admin_users:
            return "You are not authorized to manage dataset syncs."
        return dispatch_dataset_sync_tool(name, args, user_id, channel, bot, services.dataset_sync)

    if tool_category(name) == "characters":
        if user_id not in admin_users:
            return "You are not authorized to manage characters."
        return dispatch_character_tool(name, args, services.characters)

    if tool_category(name) == "bot_settings":
        if user_id not in admin_users:
            return "You are not authorized to change this bot's settings."
        return dispatch_bot_settings_tool(name, args, user_id, bot, services.bot_settings)

    if tool_category(name) == "mcp_admin":
        if user_id not in admin_users:
            return "You are not authorized to see MCP connections."
        return dispatch_mcp_tool(name, bot.bot_id)

    if name.startswith(LinearConfigs.TOOL_PREFIX):
        if user_id is None:
            return "Scheduled runs can't use Linear."
        return mcp_tools.call(bot.bot_id, admin_users, user_id, channel, thread_ts, name, args, linear_connection_ids)

    if tool_category(name) == "channel_analysis":
        requester = user_id
        if requester is None and unattended and "channel_analysis" in unattended.categories:
            if unattended.run_as is None:
                return "This scheduled question has no recorded owner, so it can't read channels. Ask an admin to schedule it again."
            requester = unattended.run_as
        if requester not in admin_users:
            return "You are not authorized to read channels for analysis."
        return dispatch_channel_analysis_tool(name, args, requester, bot, services.channel_analysis)

    if tool_category(name) == "pr_reminder":
        return dispatch_pr_reminder_tool(name, args, user_id, channel, thread_ts, bot, services.characters)

    if tool_category(name) == "data_access":
        return dispatch_data_access_tool(args, user_id, channel, thread_ts, bot, services.data_access)

    return f"Unknown tool: {name}"


@dataclass(frozen=True)
class ToolDispatcher:
    """`dispatch_tool` with its services bound: the `ToolRunner` the agent loop is given."""

    services: ToolServices

    def __call__(
        self,
        name: str,
        args: dict,
        user_id: str | None,
        admin_users: frozenset[str],
        bot: BotConfig,
        channel: str,
        thread_ts: str,
        unattended: UnattendedRun | None,
        linear_connection_ids: Mapping[str, str],
    ) -> str:
        return dispatch_tool(name, args, user_id, admin_users, bot, channel, thread_ts, self.services, unattended, linear_connection_ids)
