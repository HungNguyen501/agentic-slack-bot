"""Constants of the MCP connections."""
import re


class McpConfigs:
    """Connection names, credential kinds and Linear's endpoints."""

    NAME_RE = re.compile(r"[a-z][a-z0-9-]{1,39}")
    API_KEY = "api_key"
    CLIENT_CREDENTIALS = "client_credentials"
    AUTH_TYPES = (API_KEY, CLIENT_CREDENTIALS)
    API_KEY_PREFIX = "lin_api_"
    # Linear replaces an app's existing tokens when a request names another scope set, so every request for one app must use the stored scopes.
    DEFAULT_SCOPES = ("read", "write")
    LINEAR_GRAPHQL_URL = "https://api.linear.app/graphql"
    LINEAR_TOKEN_URL = "https://api.linear.app/oauth/token"
    HTTP_TIMEOUT_SECONDS = 30

    # What the agent may do with a granted connection. The read-only endpoint exposes read tools only, whatever the token's scopes.
    MCP_URL = "https://mcp.linear.app/mcp/readonly"
    TOOL_PREFIX = "linear__"
    CONNECTION_ARGUMENT = "mcp_connection"
    SKILL_NAME = "linear"
    TOOL_NAME_RE = re.compile(r"[a-zA-Z0-9_-]{1,64}")
    CALL_TIMEOUT_SECONDS = 30
    RESULT_CHAR_LIMIT = 20_000
    TOOLS_CACHE_TTL_SECONDS = 3600
    # A cached access token is replaced when less than this is left of it.
    TOKEN_MARGIN_SECONDS = 3600
    AUDIENCE_ADMINS = "admins"
    AUDIENCE_CHANNELS = "channels"
    CHANNEL_ID_RE = re.compile(r"[CG][A-Z0-9]{2,}")
