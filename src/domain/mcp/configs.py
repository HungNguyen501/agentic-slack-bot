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
