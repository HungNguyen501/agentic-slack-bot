"""Who a grant lets use its connection."""
from domain.mcp.configs import McpConfigs
from domain.mcp.models import McpGrant


def admits(grant: McpGrant, user_id: str, channel: str, admin_users: frozenset[str]) -> bool:
    """An `admins` grant is for the bot's admins, in the listed channels when any are listed; a `channels` grant is for anyone in them."""
    if grant.audience == McpConfigs.AUDIENCE_CHANNELS:
        return channel in grant.channel_ids
    return user_id in admin_users and (not grant.channel_ids or channel in grant.channel_ids)
