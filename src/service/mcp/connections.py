"""Add, re-key and remove MCP connections. A credential is checked against Linear before it is stored."""
from dataclasses import replace

from domain.mcp.configs import McpConfigs
from domain.mcp.errors import McpError
from domain.mcp.models import McpConnection, Workspace
from infra.clients import linear
from infra.db import mcp_connections


def _verify(auth_type: str, secret: str, client_id: str | None, scopes: tuple[str, ...]) -> Workspace:
    if not secret:
        raise McpError("The secret is empty.")
    if auth_type == McpConfigs.API_KEY:
        if not secret.startswith(McpConfigs.API_KEY_PREFIX):
            raise McpError(f"A Linear API key starts with {McpConfigs.API_KEY_PREFIX!r}.")
        return linear.workspace_for_api_key(secret)
    return linear.workspace_for_client_credentials(client_id, secret, scopes)


def _scopes(auth_type: str, scopes: tuple[str, ...]) -> tuple[str, ...]:
    # An API key carries its own permissions, set in Linear; only an app's token request names scopes.
    return (scopes or McpConfigs.DEFAULT_SCOPES) if auth_type == McpConfigs.CLIENT_CREDENTIALS else ()


def check_new(name: str, owner_bot_id: str, auth_type: str, client_id: str | None, scopes: tuple[str, ...] = ()) -> None:
    """Refuse a new connection that can't be stored, before its secret is asked for."""
    if not McpConfigs.NAME_RE.fullmatch(name):
        raise McpError("A name is 2 to 40 characters: a lower-case letter, then lower-case letters, digits or hyphens.")
    if not owner_bot_id:
        raise McpError("A bot id is required (the id column of the bots table).")
    if auth_type not in McpConfigs.AUTH_TYPES:
        raise McpError(f"The type must be one of: {', '.join(McpConfigs.AUTH_TYPES)}.")
    if (auth_type == McpConfigs.CLIENT_CREDENTIALS) != bool(client_id):
        raise McpError(f"A client id is required for {McpConfigs.CLIENT_CREDENTIALS} and not allowed otherwise.")
    if scopes and auth_type == McpConfigs.API_KEY:
        raise McpError("An API key's permissions are set in Linear, so it takes no scopes.")
    if not mcp_connections.bot_exists(owner_bot_id):
        raise McpError(f"No bot has the id {owner_bot_id}.")
    if mcp_connections.get(name):
        raise McpError(f"A connection named {name!r} already exists; use update.")
    if client_id:
        _check_app_not_connected(client_id)


def _check_app_not_connected(client_id: str) -> None:
    """One connection per OAuth app: a second one could only repeat its access, and would keep the old secret after a rotation."""
    other = next((c for c in mcp_connections.list_all() if c.client_id == client_id), None)
    if other:
        raise McpError(f"This app is already connected as {other.name!r}. Use update to change its secret.")


def add(name: str, owner_bot_id: str, auth_type: str, secret: str, client_id: str | None = None, scopes: tuple[str, ...] = ()) -> McpConnection:
    check_new(name, owner_bot_id, auth_type, client_id, scopes)
    scopes = _scopes(auth_type, scopes)
    workspace = _verify(auth_type, secret, client_id, scopes)
    connection = McpConnection(name, auth_type, owner_bot_id, workspace.id, workspace.name, client_id=client_id, scopes=scopes)
    mcp_connections.add(connection, secret)
    return connection


def existing(name: str) -> McpConnection:
    connection = mcp_connections.get(name)
    if not connection:
        raise McpError(f"No connection named {name!r}.")
    return connection


def update(name: str, secret: str) -> McpConnection:
    """Replace the secret of a connection with one that opens the same workspace."""
    connection = existing(name)
    workspace = _verify(connection.auth_type, secret, connection.client_id, connection.scopes)
    if workspace.id != connection.external_workspace_id:
        # Bots granted this connection would silently start reading another workspace.
        raise McpError(f"That secret opens the workspace {workspace.name!r}, not {connection.external_workspace_name!r}. Delete and add instead.")
    if not mcp_connections.update_secret(name, secret):
        raise McpError(f"No connection named {name!r}.")
    # The stored row was marked active with the new secret; the one read before it may say broken.
    return replace(connection, status="active")


def delete(name: str) -> None:
    if not mcp_connections.delete(name):
        raise McpError(f"No connection named {name!r}.")


def list_all() -> list[McpConnection]:
    return mcp_connections.list_all()


def list_owned(bot_id: str) -> list[McpConnection]:
    """The connections this bot owns. Another bot's are not this bot's admins' business."""
    return [c for c in mcp_connections.list_all() if c.owner_bot_id == bot_id]
