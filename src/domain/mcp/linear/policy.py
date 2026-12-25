"""Which of Linear's tools change something, which connections may use them, keeping pasted Linear credentials out of messages, and reading
the answer about one issue."""
import json

from domain.mcp.configs import McpConfigs
from domain.mcp.errors import McpError
from domain.mcp.linear.configs import LinearConfigs
from domain.mcp.models import McpConnection


def may_write(connection: McpConnection) -> bool:
    """Whether a connection's create and edit tools are offered: an app whose scopes allow writing. An API key's permissions aren't known here."""
    return connection.auth_type == McpConfigs.CLIENT_CREDENTIALS and bool(LinearConfigs.WRITE_SCOPES.intersection(connection.scopes))


def is_write_tool(name: str) -> bool:
    """Whether a Linear tool, by its name at Linear, creates or edits something."""
    return bool(LinearConfigs.WRITE_TOOL_RE.fullmatch(name))


def write_refusal(tool: str, arguments: dict) -> str | None:
    """Why an allowed write tool may not run with these arguments, or None."""
    refused = [name for name in LinearConfigs.REFUSED_ARGUMENTS if name in arguments]
    if refused:
        return LinearConfigs.ARGUMENT_REFUSED.format(names=", ".join(refused))
    if tool != LinearConfigs.COMMENT_TOOL:
        return None
    target = arguments.get("target")
    if not isinstance(target, dict) or target.get("type") not in LinearConfigs.COMMENT_TARGETS or arguments.get("addToReview"):
        return LinearConfigs.COMMENT_TARGET_REFUSED
    return None


def redact_credentials(text: str) -> str:
    """The text with every Linear key or token replaced, so that it can be queued and logged."""
    return LinearConfigs.CREDENTIAL_RE.sub(LinearConfigs.CREDENTIAL_PLACEHOLDER, text)


def holds_credential(text: str) -> bool:
    """Whether a message holds a Linear key or token, or had one replaced by `redact_credentials`."""
    return bool(LinearConfigs.CREDENTIAL_RE.search(text)) or LinearConfigs.CREDENTIAL_PLACEHOLDER in text


def issue_of(answer: str) -> dict | None:
    """The issue in the answer about one issue, `{"entities": [...]}`, or None when there is none: the list is empty, or the issue was deleted
    (Linear still returns it, marked `trashed`).

    Raises:
        McpError: The answer has another shape.
    """
    try:
        entities = json.loads(answer)["entities"]
    except (ValueError, KeyError, TypeError):
        entities = None
    # Only an empty list means "no such issue": `null`, `{}` or an empty entity is a failed read, not a missing ticket.
    if not isinstance(entities, list) or (entities and (not isinstance(entities[0], dict) or not entities[0])):
        raise McpError("Linear sent an unexpected answer.")
    return entities[0] if entities and not entities[0].get("trashed") else None
