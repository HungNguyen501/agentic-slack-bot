"""An MCP connection (without its secret) and the workspace a credential opens."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Workspace:
    id: str
    name: str


@dataclass(frozen=True)
class McpConnection:
    name: str
    auth_type: str
    owner_bot_id: str
    external_workspace_id: str
    external_workspace_name: str
    status: str = "active"
    client_id: str | None = None
    scopes: tuple[str, ...] = ()


@dataclass(frozen=True)
class McpGrant:
    connection_name: str
    bot_id: str
    audience: str
    channel_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class McpTool:
    name: str
    description: str
    input_schema: dict
