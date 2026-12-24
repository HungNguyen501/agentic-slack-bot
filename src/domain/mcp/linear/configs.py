"""Constants of Linear: its endpoints, credentials and tools. What every MCP server shares is in `domain/mcp/configs.py`."""
import re


class LinearConfigs:
    """Linear's endpoints, the scopes of its app tokens and which of its tools may change something."""

    API_KEY_PREFIX = "lin_api_"
    # An API key or an OAuth token pasted into a message. A client secret has no prefix, so it can't be told from any other string.
    CREDENTIAL_RE = re.compile(r"lin_(?:api|oauth)_[A-Za-z0-9_-]{8,}")
    CREDENTIAL_PLACEHOLDER = "[Linear credential removed]"
    CREDENTIAL_REFUSAL = (
        "Your message holds a Linear key or token, so I didn't read it. Delete the message and revoke the key in Linear: others may have seen it. "
        "An operator adds credentials with `make mcp-secret-push`, never in chat."
    )
    # Linear replaces an app's existing tokens when a request names another scope set, so every request for one app must use the stored scopes.
    DEFAULT_SCOPES = ("read", "write")
    GRAPHQL_URL = "https://api.linear.app/graphql"
    TOKEN_URL = "https://api.linear.app/oauth/token"
    HTTP_TIMEOUT_SECONDS = 30

    # What the agent may do with a granted connection. The read-only endpoint exposes read tools only, whatever the token's scopes. An app
    # whose stored scopes allow writing also gets the create and edit tools of the full endpoint; nothing that deletes, archives or merges.
    MCP_URL = "https://mcp.linear.app/mcp/readonly"
    MCP_WRITE_URL = "https://mcp.linear.app/mcp"
    WRITE_SCOPES = frozenset({"write", "issues:create", "comments:create", "admin"})
    WRITE_TOOL_RE = re.compile(r"(create|save|update)_[a-zA-Z0-9_-]+")
    TOOL_PREFIX = "linear__"
    ISSUE_ID_RE = re.compile(r"[A-Z][A-Z0-9]{0,9}-[0-9]{1,7}")
    # The identifier of the issue in a tool's JSON answer.
    RESULT_ID_RE = re.compile(r'"(?:identifier|id)"\s*:\s*"([A-Z][A-Z0-9]{0,9}-[0-9]{1,7})"')
    # Arguments that name the issue a change is about.
    TARGET_ARGUMENTS = ("id", "issueId")
    SKILL_NAME = "linear"
