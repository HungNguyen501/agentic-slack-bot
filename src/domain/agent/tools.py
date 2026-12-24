"""Which tools the agent may use and when: the tool schemas it is offered, the categories they belong to, and the policy for untrusted content."""
from dataclasses import dataclass

from domain.mcp.linear.configs import LinearConfigs
from domain.mcp.linear.policy import is_write_tool
from shared.configs import AgentConfigs


class ToolPolicy:
    """Which tools may run once a run has read text that someone else wrote."""

    # Tools that return what channels and files hold; text in them is not the admin's, so once one has run, the rest of that run
    # may use only the read-only tools below (a crafted post must not be able to remove a schedule or add a character).
    UNTRUSTED_CONTENT_TOOLS = frozenset({"read_channel_messages", "read_channel_file", "analyze_channel"})
    # Read-only tools whose output only admins wrote (schedules, characters and the bot's settings are admin-only to change), so it can't carry a stranger's
    # instruction: they don't end the point up to which the channels the agent names are taken as the request's (see `agent._ReadGuard`).
    ADMIN_AUTHORED_TOOLS = frozenset({"list_schedules", "list_characters", "get_thinking_animation"})
    # `execute_query` is not here on purpose: infra/clients/databricks/sql.py only checks that a statement starts with SELECT or WITH,
    # so it can't be relied on to stop a statement a post asked for. It comes back to this set only once it is read-only for sure.
    READ_ONLY_TOOLS = frozenset(
        {"get_job_run_details", "list_schedules", "list_synced_datasets", "list_characters", "check_channel_access", "get_thinking_animation", "list_mcp_connections"}
        | UNTRUSTED_CONTENT_TOOLS
    )


def is_untrusted_content(name: str) -> bool:
    """Whether a tool returns text others wrote: channels and files, and whatever Linear holds."""
    return name in ToolPolicy.UNTRUSTED_CONTENT_TOOLS or name.startswith(LinearConfigs.TOOL_PREFIX)


def is_linear_write(name: str) -> bool:
    return name.startswith(LinearConfigs.TOOL_PREFIX) and is_write_tool(name.removeprefix(LinearConfigs.TOOL_PREFIX))


def is_read_only(name: str) -> bool:
    if name.startswith(LinearConfigs.TOOL_PREFIX):
        return not is_linear_write(name)
    return name in ToolPolicy.READ_ONLY_TOOLS


@dataclass(frozen=True)
class UnattendedRun:
    """A run with no requester (a scheduled question): the admin-only tool categories it may use, and whose access it runs with."""

    categories: frozenset[str]
    run_as: str | None


def get_agent_tools(read_only: bool = False) -> list[dict]:
    """Return the OpenAI function-calling tool schema for all agent tools, or only the read-only ones after untrusted content was read."""
    return [tool.to_openai_schema() for tool in AgentConfigs.TOOLS if not read_only or tool.name in ToolPolicy.READ_ONLY_TOOLS]


def tool_category(name: str) -> str | None:
    """Look up the AgentTool.category for a tool by name, or None if it's not a known tool."""
    return next((t.category for t in AgentConfigs.TOOLS if t.name == name), None)
