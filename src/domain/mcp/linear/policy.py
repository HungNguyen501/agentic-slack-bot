"""Which of Linear's tools change something, which connections may use them, and keeping pasted Linear credentials out of messages."""
from domain.mcp.configs import McpConfigs
from domain.mcp.linear.configs import LinearConfigs
from domain.mcp.models import McpConnection


def may_write(connection: McpConnection) -> bool:
    """Whether a connection's create and edit tools are offered: an app whose scopes allow writing. An API key's permissions aren't known here."""
    return connection.auth_type == McpConfigs.CLIENT_CREDENTIALS and bool(LinearConfigs.WRITE_SCOPES.intersection(connection.scopes))


def is_write_tool(name: str) -> bool:
    """Whether a Linear tool, by its name at Linear, creates or edits something."""
    return bool(LinearConfigs.WRITE_TOOL_RE.fullmatch(name))


def redact_credentials(text: str) -> str:
    """The text with every Linear key or token replaced, so that it can be queued and logged."""
    return LinearConfigs.CREDENTIAL_RE.sub(LinearConfigs.CREDENTIAL_PLACEHOLDER, text)


def holds_credential(text: str) -> bool:
    """Whether a message holds a Linear key or token, or had one replaced by `redact_credentials`."""
    return bool(LinearConfigs.CREDENTIAL_RE.search(text)) or LinearConfigs.CREDENTIAL_PLACEHOLDER in text
