"""Errors of the MCP connections. Their text is safe to show: it never holds a credential."""


class McpError(Exception):
    """A connection could not be read, verified or changed."""


class McpAuthError(McpError):
    """The server did not accept the token."""
