"""MCP handler: list the connections granted to this bot. Never a secret or a client id in a reply."""
from domain.mcp.configs import McpConfigs
from domain.mcp.errors import McpError
from domain.mcp.models import McpGrant
from service.mcp import grants


def _describe(grant: McpGrant) -> str:
    if grant.audience == McpConfigs.AUDIENCE_ADMINS:
        return "this bot's admins"
    return f"anyone in {', '.join(f'<#{c}>' for c in grant.channel_ids)}"


def _list(bot_id: str) -> str:
    entries = grants.for_bot(bot_id)
    if not entries:
        return "This bot has no MCP connection. An operator grants one with `make mcp-grant`."
    lines = ["MCP connections:"]
    for c, grant in entries:
        scopes = f", scopes {', '.join(c.scopes)}" if c.scopes else ""
        access = "may create and edit" if grant.can_write else "read only"
        lines.append(f"- {c.name}: Linear, workspace {c.external_workspace_name!r}, {c.auth_type}, {c.status}{scopes}, for {_describe(grant)}, {access}")
    return "\n".join(lines)


def dispatch_mcp_tool(name: str, bot_id: str) -> str:
    try:
        if name == "list_mcp_connections":
            return _list(bot_id)
    except McpError as exc:
        return str(exc)
    return f"Unknown MCP tool: {name}"
