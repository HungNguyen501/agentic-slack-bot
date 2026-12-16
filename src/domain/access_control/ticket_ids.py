"""The data access form's ticket id: a Linear id typed in a few ways, kept in one."""
from domain.access_control.configs import AccessControlConfigs


def normalise_ticket_id(raw: str | None) -> str | None:
    """Return the ticket id as `KEY-123` (upper case, no spaces, the number without leading zeros), or None when it is not a Linear-style id.

    One ticket is one branch and pull request, so "CENG-0123" and "CENG-123" must be the same id. Only ASCII digits count: a regex digit class
    also matches the digits of other scripts, which would name a ticket no one can type.

    Args:
        raw: What was typed, e.g. "CENG - 1689" or "ceng-1689".
    """
    match = AccessControlConfigs.TICKET_ID_PATTERN.match(raw or "")
    return f"{match.group(1).upper()}-{int(match.group(2))}" if match else None
