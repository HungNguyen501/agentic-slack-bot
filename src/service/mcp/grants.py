"""Which bots may use a connection, and who of their users. Changed by an operator (`make mcp-grant` / `mcp-revoke`), never from Slack."""
from typing import NamedTuple

from domain.mcp.configs import McpConfigs
from domain.mcp.errors import McpError
from domain.mcp.linear.policy import may_write
from domain.mcp.models import McpConnection, McpGrant
from infra.db import mcp_connections, mcp_grants


class GrantedConnection(NamedTuple):
    connection: McpConnection
    grant: McpGrant


def grant(name: str, bot_id: str, channel_ids: tuple[str, ...] = (), can_write: bool = False) -> McpGrant:
    """Let the bot use the connection: its admins only, or anyone in the channels when channels are given. Reading only, unless `can_write`."""
    if any(not McpConfigs.CHANNEL_ID_RE.fullmatch(c) for c in channel_ids):
        raise McpError("Give channels by their Slack ID, such as C0123ABCD.")
    if not mcp_connections.bot_exists(bot_id):
        raise McpError(f"No bot has the id {bot_id!r}.")
    if can_write:
        connection = mcp_connections.get(name)
        if connection and not may_write(connection):
            raise McpError(f"{name!r} can only be read: writing needs client credentials with a write scope.")
    audience = McpConfigs.AUDIENCE_CHANNELS if channel_ids else McpConfigs.AUDIENCE_ADMINS
    new = McpGrant(name, bot_id, audience, channel_ids, can_write=can_write)
    if not mcp_grants.upsert(new):
        raise McpError(f"No connection named {name!r}.")
    return new


def revoke(name: str, bot_id: str) -> None:
    if not mcp_grants.revoke(name, bot_id):
        raise McpError(f"The bot {bot_id!r} has no grant on {name!r}.")


def for_bot(bot_id: str) -> list[GrantedConnection]:
    """The connections granted to the bot, each with the bot's own grant."""
    own = {g.connection_name: g for g in mcp_grants.for_bot(bot_id)}
    return [GrantedConnection(c, own[c.name]) for c in mcp_connections.list_for_bot(bot_id) if c.name in own]


def all_grants() -> list[McpGrant]:
    return mcp_grants.list_all()
