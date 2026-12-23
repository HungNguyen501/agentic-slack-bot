"""Grant and revoke a bot's use of a connection. Only the admins of the bot that owns a connection decide who gets it; the admin check
itself is the tool category's gate (`api.dispatch`), so every function here takes the bot the request was made to."""
from typing import NamedTuple

from domain.mcp.configs import McpConfigs
from domain.mcp.errors import McpError
from domain.mcp.models import McpConnection, McpGrant
from infra.db import mcp_connections, mcp_grants


class ConnectionOverview(NamedTuple):
    connection: McpConnection
    owned: bool
    grants: list[McpGrant]


def _target_bot(bot_id: str, app_id: str | None) -> str:
    if not app_id:
        return bot_id
    target = mcp_grants.bot_id_for_app(app_id)
    if not target:
        raise McpError(f"No active bot has the Slack app id {app_id!r}.")
    return target


def _owned_by(name: str, bot_id: str) -> bool:
    connection = mcp_connections.get(name)
    return bool(connection) and connection.owner_bot_id == bot_id


def grant(bot_id: str, user_id: str, name: str, audience: str, channel_ids: tuple[str, ...], app_id: str | None = None) -> McpGrant:
    if audience not in (McpConfigs.AUDIENCE_ADMINS, McpConfigs.AUDIENCE_CHANNELS):
        raise McpError("The audience is either 'admins' or 'channels'.")
    if audience == McpConfigs.AUDIENCE_CHANNELS and not channel_ids:
        raise McpError("Name the channels whose members may use it.")
    if any(not McpConfigs.CHANNEL_ID_RE.fullmatch(c) for c in channel_ids):
        raise McpError("Give channels by their Slack ID, such as C0123ABCD.")
    # The same answer for a missing connection and another bot's, so names can't be probed.
    if not _owned_by(name, bot_id):
        raise McpError(f"This bot owns no connection named {name!r}.")
    new = McpGrant(name, _target_bot(bot_id, app_id), audience, channel_ids)
    mcp_grants.upsert(new, user_id)
    return new


def revoke(bot_id: str, name: str, app_id: str | None = None) -> None:
    target = _target_bot(bot_id, app_id)
    if target != bot_id and not _owned_by(name, bot_id):
        raise McpError(f"Only the bot that owns {name!r} can revoke another bot's access.")
    if not mcp_grants.revoke(name, target):
        raise McpError(f"There is no grant of {name!r} to revoke.")


def overview(bot_id: str) -> list[ConnectionOverview]:
    """The connections the bot owns, with every grant, and those granted to it by others, with its own grant only."""
    own_grants = {g.connection_name: g for g in mcp_grants.for_bot(bot_id)}
    result = []
    for connection in mcp_connections.list_all():
        if connection.owner_bot_id == bot_id:
            result.append(ConnectionOverview(connection, True, mcp_grants.for_connection(connection.name)))
        elif connection.name in own_grants:
            result.append(ConnectionOverview(connection, False, [own_grants[connection.name]]))
    return result
