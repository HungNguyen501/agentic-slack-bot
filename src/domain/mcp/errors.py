"""Errors of the MCP connections. Their text is safe to show: it never holds a credential."""


class McpError(Exception):
    """A connection could not be read, verified or changed."""

    # True when a tool call had already gone out when this happened, so it may have been carried out.
    request_sent = False


class McpAuthError(McpError):
    """The server did not accept the token."""
