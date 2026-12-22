"""Databricks workspace SCIM writes: create service principals and manage group membership, and the Supabase pointer to the principals.

Like principals.py, real HTTP/transport failures propagate (RQ's retry/failure handling) rather
than being swallowed — this is called from the reviewer-approval workflow, not the LLM tool layer.
"""
import logging
from collections.abc import Callable

from domain.access_control.emails import service_principal_name, service_principal_names
from domain.access_control.errors import GroupRollbackError, PrincipalCacheError, ServicePrincipalNotFoundError
from infra.clients.databricks import (
    add_group_member,
    create_service_principal,
    get_service_principal,
    list_scim_resources,
    remove_group_member,
    set_service_principal_active,
)
from infra.db import service_principals as principal_cache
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


def _find_via_pointer(email: str) -> dict | None:
    """The principal the Supabase pointer names, read from Databricks by id (live `active` and groups), or None when there is no pointer, it is
    unreadable, or the principal it names is gone or no longer has a display name of this email (the stale pointer is dropped)."""
    try:
        cached = principal_cache.get(email)
    except PrincipalCacheError:
        log.warning("Could not read the service principal pointer of %s; listing the workspace instead", email)
        return None
    if cached is None:
        return None
    try:
        sp = get_service_principal(cached.databricks_id)
    except ServicePrincipalNotFoundError:
        sp = None
    name = str(sp.get("displayName", "")).lower() if sp is not None else ""
    if name == service_principal_name(email.lower()):
        return sp
    if name in service_principal_names(email.lower()):
        # An older name (`svc-svc-a@x`, the bare email) may sit next to the canonical principal: the listing decides which one the email means.
        return None
    try:
        principal_cache.delete(email)
    except PrincipalCacheError:
        log.warning("Could not drop the stale service principal pointer of %s", email)
    return None


def _remember(email: str, sp: dict) -> None:
    try:
        principal_cache.upsert(email, sp["displayName"], sp["applicationId"], sp["id"], sp.get("active") is not False)
    except PrincipalCacheError:
        log.warning("Could not record the service principal pointer of %s", email)


def remember_inactive(email: str) -> None:
    """Record in the pointer that the email's principal is inactive. A failure is only logged: Databricks is what decides."""
    try:
        principal_cache.set_active(email, False)
    except PrincipalCacheError:
        log.warning("Could not mark the service principal pointer of %s inactive", email)


def find_or_create_service_principal(email: str, before_change: Callable[[], None]) -> dict:
    """Find the service principal of an email (named by `service_principal_name`) and make sure it is active, creating it if it doesn't exist.

    Args:
        email: The verified user_email the access request was submitted for.
        before_change: Called just before this call creates the principal or reactivates an inactive one (a cancelled request's principal
            is deactivated, and a later approval for the same email brings it back), and not at all when the principal is already active.
            The caller records there that the approval is about to make it: recorded afterwards, a failure between the change and the
            record would leave a retry finding an active principal and never knowing it was ours.

    Returns:
        The service principal's SCIM resource (id, applicationId, displayName, ...).

    The Supabase pointer only saves the listing: the principal it names is read from Databricks by id, so existence, `active` and groups are
    always Databricks's. A pointer that is missing, unreadable or stale falls back to the listing and is written again.

    Raises:
        PrincipalCacheError: The recorded credential expiry could not be cleared before reactivating a principal (nothing was changed).
    """
    display_name = service_principal_name(email)
    sp = _find_via_pointer(email) or find_service_principal_by_email(email)
    if sp is None:
        before_change()
        sp = create_service_principal(display_name)
        log.info("Created service principal %s (id=%s)", display_name, sp.get("id"))
    elif sp.get("active") is False:
        before_change()
        # A reactivated principal needs a new secret, and the expiry recorded for its last one would make a retry skip it if the write that
        # follows fails. Cleared before the change, so it must succeed: with it unreadable the approval stops here, with nothing changed.
        principal_cache.set_credentials_expire_time(email, sp["id"], None)
        set_service_principal_active(sp["id"], True)
        sp = {**sp, "active": True}
        log.info("Reactivated service principal %s (id=%s)", display_name, sp.get("id"))
    _remember(email, sp)
    return sp


def add_to_groups(sp: dict, groups: list[str]) -> dict[str, str]:
    """Add a service principal to the requested groups it is not in yet (a name the workspace lacks is skipped with a warning). All or none: when
    one group fails, the ones this call had added are taken off again before the error propagates.

    Returns:
        The memberships this call added, {group name: group id}, so a later failed approval can take back those and no others.

    Raises:
        GroupRollbackError: A group failed and some of the ones already added could not be taken off again (chained from the failure).
    """
    current_group_ids = {g.get("value") for g in sp.get("groups", [])}
    added: dict[str, str] = {}
    for name, group_id in _find_group_ids(groups).items():
        if group_id in current_group_ids:
            continue
        try:
            add_group_member(group_id, sp["id"])
        except Exception as exc:
            # The failing add may have been applied with its reply lost (a timeout), so that group is rolled back too when it can't be shown
            # absent: a membership read tells, and a read that fails leaves it in the rollback, where a failure to take it off is reported.
            rollback = {**added, **({} if _is_absent(sp["id"], group_id) else {name: group_id})}
            failed = remove_from_groups(sp["id"], rollback)
            if failed:
                raise GroupRollbackError(failed) from exc
            raise
        added[name] = group_id
        log.info("Added %s to group %s", sp.get("displayName"), name)
    return added


def _is_absent(service_principal_id: str, group_id: str) -> bool:
    """Whether a live read shows the principal is not in the group; False when it is, or when the read fails (it is not known to be absent)."""
    try:
        live = get_service_principal(service_principal_id)
    except Exception:
        log.warning("Could not read the groups of service principal id=%s to check group %s", service_principal_id, group_id)
        return False
    return group_id not in {g.get("value") for g in live.get("groups", [])}


def remove_from_groups(service_principal_id: str, memberships: dict[str, str]) -> list[str]:
    """Take a service principal out of the groups `add_to_groups` added it to ({group name: group id}); the ones it was in before are not in
    `memberships`. A failure is logged and does not stop the others.

    Returns:
        The names of the groups it could not be taken out of.
    """
    failed = []
    for name, group_id in memberships.items():
        try:
            remove_group_member(group_id, service_principal_id)
        except Exception:  # whatever the Databricks client raises (the service layer holds no HTTP library): the others are still tried
            log.exception("Could not remove service principal id=%s from group %s", service_principal_id, name)
            failed.append(name)
        else:
            log.info("Removed service principal id=%s from group %s", service_principal_id, name)
    return failed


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
