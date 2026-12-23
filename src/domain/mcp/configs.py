"""Constants every MCP connection shares; a server's own are in its folder (`domain/mcp/linear/`)."""
import re


class McpConfigs:
    """Connection names, credential kinds, limits on tool calls and who a grant admits."""

    NAME_RE = re.compile(r"[a-z][a-z0-9-]{1,39}")
    API_KEY = "api_key"
    CLIENT_CREDENTIALS = "client_credentials"
    AUTH_TYPES = (API_KEY, CLIENT_CREDENTIALS)

    # Running a granted connection's tools.
    CONNECTION_ARGUMENT = "mcp_connection"
    TOOL_NAME_RE = re.compile(r"[a-zA-Z0-9_-]{1,64}")
    CALL_TIMEOUT_SECONDS = 30
    RESULT_CHAR_LIMIT = 20_000
    TOOLS_CACHE_TTL_SECONDS = 3600
    # A cached access token is replaced when less than this is left of it.
    TOKEN_MARGIN_SECONDS = 3600
    # Who the audit log names for a grant or revoke: they are made with `make`, outside Slack.
    OPERATOR = "operator"
    # Audit outcomes of a create or edit: `attempted` is written before it is sent, so one that stays means nobody knows how it ended.
    ATTEMPTED = "attempted"
    DONE = "ok"
    UNKNOWN = "unknown"
    # How many of a thread's changes the model is told about.
    CHANGES_LIMIT = 20
    AUDIENCE_ADMINS = "admins"
    AUDIENCE_CHANNELS = "channels"
    CHANNEL_ID_RE = re.compile(r"[CG][A-Z0-9]{2,}")
