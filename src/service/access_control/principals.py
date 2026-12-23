"""Databricks workspace SCIM lookups for users and service principals.

Unlike infra.clients.databricks.sql/jobs (which swallow errors into strings for the LLM tool-call layer), these
functions are called from worker business logic — so real HTTP/transport failures are left to
propagate (RQ's retry/failure handling), and None is reserved strictly for "no match found".
"""
import logging

from domain.access_control.emails import service_principal_names
from infra.clients.databricks import list_scim_resources

log = logging.getLogger(__name__)


def _match_user(email: str, users: list[dict]) -> dict | None:
    needle = email.strip().lower()
    for user in users:
        candidates = [user.get("userName", "")] + [e.get("value", "") for e in user.get("emails", [])]
        if any(needle == c.lower() for c in candidates if c):
            return user
    return None


def _match_service_principal(email: str, service_principals: list[dict]) -> dict | None:
    """The service principal of an email. Several can match (`svc-a@x` and a legacy `svc-svc-a@x`, or the bare email): the one whose name comes
    first in `service_principal_names` wins, the canonical name before the old ones, whatever the order of the listing."""
    names = service_principal_names(email.strip().lower())
    matches = [sp for sp in service_principals if sp.get("displayName", "").lower() in names]
    if len(matches) > 1:
        log.warning("%d service principals match one request (ids %s); using the one named by service_principal_name", len(matches), [sp.get("id") for sp in matches])
    return min(matches, key=lambda sp: names.index(sp["displayName"].lower()), default=None)


def find_user_by_email(email: str) -> dict | None:
    """Find a workspace user whose userName or any email exactly matches the given address (case-insensitive).

    Args:
        email: The email address submitted on the access request form.

    Returns:
        The matching SCIM User resource, or None if no user matches.
    """
    return _match_user(email, list_scim_resources("Users"))


def find_service_principal_by_email(email: str) -> dict | None:
    """Find a service principal whose displayName is `service_principal_name(email)` (case-insensitive, exact match).

    Args:
        email: The email address submitted on the access request form (a service principal's
            displayName is conventionally "svc-<email>").

    Returns:
        The matching SCIM ServicePrincipal resource, or None if no service principal matches.
    """
    return _match_service_principal(email, list_scim_resources("ServicePrincipals"))


def find_users_by_emails(emails: list[str]) -> dict[str, dict | None]:
    """Batch version of find_user_by_email — lists workspace Users once and matches every
    requested email against that single list, instead of one full paginated listing per email
    (which is what made multi-email form submissions time out).

    Args:
        emails: Email addresses submitted on the access request form.

    Returns:
        {email: matching SCIM User resource or None}, one entry per input email.
    """
    users = list_scim_resources("Users")
    return {email: _match_user(email, users) for email in emails}


def find_service_principals_by_emails(emails: list[str]) -> dict[str, dict | None]:
    """Batch version of find_service_principal_by_email — lists workspace ServicePrincipals
    once and matches every requested email against that single list.

    Args:
        emails: Email addresses submitted on the access request form.

    Returns:
        {email: matching SCIM ServicePrincipal resource or None}, one entry per input email.
    """
    service_principals = list_scim_resources("ServicePrincipals")
    return {email: _match_service_principal(email, service_principals) for email in emails}
