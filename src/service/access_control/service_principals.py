"""Databricks workspace SCIM writes: create service principals and manage group membership.

Like principals.py, real HTTP/transport failures propagate (RQ's retry/failure handling) rather
than being swallowed — this is called from the reviewer-approval workflow, not the LLM tool layer.
"""
import logging
from collections.abc import Callable

from domain.access_control.errors import ServicePrincipalNotFoundError
from infra.clients.databricks import add_group_member, create_service_principal, list_scim_resources, set_service_principal_active
from service.access_control.principals import find_service_principal_by_email

log = logging.getLogger("service.access_control.service_principals")


def list_service_principals() -> list[dict]:
    """List every service principal in the workspace, each with its current group memberships.

    Returns:
        Raw SCIM ServicePrincipal resources (id, applicationId, displayName, active, groups, ...).
    """
    return list_scim_resources("ServicePrincipals")


def _find_group_ids(group_names: list[str]) -> dict[str, str]:
    """Resolve group display names to their SCIM group ids.

    Args:
        group_names: Group display names requested on the access request form.

    Returns:
        {display_name: group_id} for every name that was found; silently omits any that
        don't match an existing workspace group.
    """
    groups_by_name = {g.get("displayName"): g.get("id") for g in list_scim_resources("Groups")}
    resolved = {}
    for name in group_names:
        group_id = groups_by_name.get(name)
        if group_id is None:
            log.warning("No workspace group named %r found; skipping", name)
            continue
        resolved[name] = group_id
    return resolved


def find_or_create_service_principal(email: str, before_change: Callable[[], None]) -> dict:
    """Find the "svc-<email>" service principal and make sure it is active, creating it if it doesn't exist.

    Args:
        email: The verified user_email the access request was submitted for.
        before_change: Called just before this call creates the principal or reactivates an inactive one (a cancelled request's principal
            is deactivated, and a later approval for the same email brings it back), and not at all when the principal is already active.
            The caller records there that the approval is about to make it: recorded afterwards, a failure between the change and the
            record would leave a retry finding an active principal and never knowing it was ours.

    Returns:
        The service principal's SCIM resource (id, applicationId, displayName, ...).
    """
    display_name = f"svc-{email}"
    sp = find_service_principal_by_email(email)
    if sp is None:
        before_change()
        sp = create_service_principal(display_name)
        log.info("Created service principal %s (id=%s)", display_name, sp.get("id"))
    elif sp.get("active") is False:
        before_change()
        set_service_principal_active(sp["id"], True)
        sp = {**sp, "active": True}
        log.info("Reactivated service principal %s (id=%s)", display_name, sp.get("id"))
    return sp


def add_to_groups(sp: dict, groups: list[str]) -> None:
    """Add a service principal to the requested groups it is not in yet (a name the workspace lacks is skipped with a warning)."""
    current_group_ids = {g.get("value") for g in sp.get("groups", [])}
    for name, group_id in _find_group_ids(groups).items():
        if group_id in current_group_ids:
            continue
        add_group_member(group_id, sp["id"])
        log.info("Added %s to group %s", sp.get("displayName"), name)


def deactivate_service_principal(service_principal_id: str) -> None:
    """Deactivate a service principal (it stays in the workspace and keeps its groups, so an approval can reactivate it).

    One that no longer exists (an administrator deleted it) counts as deactivated: failing here would block the rest of a cancel for good.
    """
    try:
        set_service_principal_active(service_principal_id, False)
    except ServicePrincipalNotFoundError:
        log.warning("Service principal id=%s no longer exists; nothing to deactivate", service_principal_id)
        return
    log.info("Deactivated service principal id=%s", service_principal_id)
