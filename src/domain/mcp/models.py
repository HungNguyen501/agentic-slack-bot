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
    external_workspace_id: str
    external_workspace_name: str
    status: str = "active"
    client_id: str | None = None
    scopes: tuple[str, ...] = ()
    # Empty until the database has given it one. A name can be deleted and used again, the id can't.
    id: str = ""


@dataclass(frozen=True)
class McpGrant:
    connection_name: str
    bot_id: str
    audience: str
    channel_ids: tuple[str, ...] = ()
    connection_id: str = ""
    can_write: bool = False


@dataclass(frozen=True)
class McpTool:
    name: str
    description: str
    input_schema: dict


@dataclass(frozen=True)
class McpCredential:
    """A connection's secret and which of its secrets it is."""

    secret: str
    version: int


@dataclass(frozen=True)
class McpChange:
    """A create or edit made, or possibly made, from a thread."""

    connection_name: str
    tool: str
    target: str
    outcome: str
