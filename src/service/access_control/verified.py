"""Turning a stored access request back into the verified record that the rule and pull request text are built from."""
from domain.access_control.access_request_submission import VerifiedAccessRequest
from infra.db.access_requests import AccessRequest


def verified_of(row: AccessRequest) -> VerifiedAccessRequest:
    """The request as stored: its own display name and principal (an approval passes the ones it resolved to `to_verified` instead)."""
    return to_verified(row, row.display_name, row.principal)


def to_verified(row: AccessRequest, display_name: str, principal: str) -> VerifiedAccessRequest:
    return VerifiedAccessRequest(
        ticket_id=row.ticket_id,
        display_name=display_name,
        user_email=row.user_email,
        principal=principal,
        filter_column=row.filter_column,
        allowed_value=row.allowed_value,
        scope_column=row.scope_column,
        scope_value=row.scope_value,
        principal_type=row.principal_type,
        groups=row.groups,
        tags=row.tags,
    )
