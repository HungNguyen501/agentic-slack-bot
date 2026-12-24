"""How a database failure of the MCP tables is reported."""
import psycopg

from domain.mcp.errors import McpError


def database_failed(exc: psycopg.Error) -> McpError:
    """The error to raise, `from None`, for a failed statement.

    It names only the error's class: a database message can quote the values of the statement, and one of them is a secret.
    """
    return McpError(f"The database request failed ({type(exc).__name__}).")
