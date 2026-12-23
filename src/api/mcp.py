"""MCP handlers: list, grant and revoke connections. Never a secret or a client id in a reply."""
from domain.mcp.configs import McpConfigs
from domain.mcp.errors import McpError
from domain.mcp.models import McpGrant
from service.mcp import grants


def _describe(grant: McpGrant) -> str:
    where = f" in {', '.join(f'<#{c}>' for c in grant.channel_ids)}" if grant.channel_ids else ""
    who = "anyone" if grant.audience == McpConfigs.AUDIENCE_CHANNELS else "the bot's admins"
    return f"bot {grant.bot_id}: {who}{where}"


def _list(bot_id: str) -> str:
    entries = grants.overview(bot_id)
    if not entries:
        return "This bot has no MCP connection, owned or granted. An operator adds one with `make mcp-secret-push`."
    lines = ["MCP connections:"]
    for c, owned, granted in entries:
        scopes = f", scopes {', '.join(c.scopes)}" if c.scopes else ""
        owner = "owned by this bot" if owned else "granted to this bot by its owner"
        lines.append(f"- {c.name}: Linear, workspace {c.external_workspace_name!r}, {c.auth_type}, {c.status}{scopes}, {owner}")
        lines += [f"    granted to {_describe(g)}" for g in granted] or ["    not granted to any bot"]
    return "\n".join(lines)


def dispatch_mcp_tool(name: str, args: dict, user_id: str, bot_id: str) -> str:
    try:
        if name == "list_mcp_connections":
            return _list(bot_id)
        if name == "grant_mcp_access":
            made = grants.grant(
                bot_id,
                user_id,
                str(args.get("connection", "")),
                args.get("audience") or McpConfigs.AUDIENCE_ADMINS,
                tuple(args.get("channel_ids") or ()),
                args.get("bot_app_id"),
            )
            return f"Granted read access to {made.connection_name} for {_describe(made)}."
        if name == "revoke_mcp_access":
            grants.revoke(bot_id, str(args.get("connection", "")), args.get("bot_app_id"))
            return f"Revoked access to {args.get('connection')}."
    except McpError as exc:
        return str(exc)
    return f"Unknown MCP tool: {name}"
