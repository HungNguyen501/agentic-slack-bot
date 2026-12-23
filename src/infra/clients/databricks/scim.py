"""Databricks workspace SCIM v2 client — raw collection listing and writes, no business logic.

Real HTTP/transport failures propagate to the caller (RQ's retry/failure handling) rather than
being swallowed into strings like sql.py/jobs.py do for the LLM tool-call layer.
"""
import logging
import time

import httpx

from domain.access_control.errors import ServicePrincipalNotFoundError

from .client import DatabricksConfigs, auth_headers, raise_for_status_with_body

log = logging.getLogger("infra.clients.databricks.scim")


def list_scim_resources(resource_path: str, timeout: float = 30.0, total_timeout: float | None = None) -> list[dict]:
    """Page through a workspace SCIM v2 collection and return all Resources.

    Args:
        resource_path: SCIM resource name, e.g. "Users", "ServicePrincipals", or "Groups".
        timeout: Seconds each page request may take.
        total_timeout: Seconds the whole listing may take, all pages together; a listing still going when it runs out raises
            `httpx.ReadTimeout`. None means no overall limit.

    Returns:
        All resources across all pages, up to the safety cap (logs a warning if the cap is
        hit before totalResults is exhausted).
    """
    resources: list[dict] = []
    start_index = 1
    deadline = time.monotonic() + total_timeout if total_timeout is not None else None

    for page_num in range(DatabricksConfigs.SCIM_MAX_PAGES):
        page_timeout = timeout
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise httpx.ReadTimeout(f"Listing {resource_path} took longer than {total_timeout} s")
            page_timeout = min(timeout, remaining)
        resp = httpx.get(
            f"{DatabricksConfigs.HOST}/api/2.0/preview/scim/v2/{resource_path}",
            headers=auth_headers(),
            params={"startIndex": start_index, "count": DatabricksConfigs.SCIM_PAGE_SIZE},
            timeout=page_timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        page = data.get("Resources", [])
        resources.extend(page)

        total = data.get("totalResults", 0)
        start_index += DatabricksConfigs.SCIM_PAGE_SIZE
        if not page or start_index > total:
            return resources

        if page_num == DatabricksConfigs.SCIM_MAX_PAGES - 1:
            log.warning(
                "Hit the %d-page safety cap listing %s; %d of %d fetched",
                DatabricksConfigs.SCIM_MAX_PAGES, resource_path, len(resources), total,
            )

    return resources


def _principal_url(service_principal_id: str) -> str:
    return f"{DatabricksConfigs.HOST}/api/2.0/preview/scim/v2/ServicePrincipals/{service_principal_id}"


def get_service_principal(service_principal_id: str) -> dict:
    """Read one workspace service principal by its SCIM id (displayName, applicationId, active and its groups).

    Raises:
        ServicePrincipalNotFoundError: The workspace has no service principal with this id.
    """
    resp = httpx.get(
        _principal_url(service_principal_id),
        headers=auth_headers(),
        timeout=30.0,
    )
    if resp.status_code == 404:
        raise ServicePrincipalNotFoundError(service_principal_id)
    raise_for_status_with_body(resp)
    return resp.json()


def create_service_principal(display_name: str) -> dict:
    """Create a new service principal in the workspace."""
    resp = httpx.post(
        f"{DatabricksConfigs.HOST}/api/2.0/preview/scim/v2/ServicePrincipals",
        headers={**auth_headers(), "Content-Type": "application/json"},
        json={
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServicePrincipal"],
            "displayName": display_name,
            "active": True,
        },
        timeout=30.0,
    )
    raise_for_status_with_body(resp)
    return resp.json()


def add_group_member(group_id: str, member_id: str) -> None:
    """Add a principal to an account-level SCIM group via a Patch operation.

    Groups like gpt-users are account-level (federated into the workspace) — the workspace
    preview SCIM Groups endpoint can list/read them (see list_scim_resources) but rejects
    membership PATCHes with "can only be managed in account". Membership writes have to go
    through the account SCIM proxy instead, matching the org's existing access_control.py
    reference (add_users_to_group/remove_user_from_group), body shape included.
    """
    resp = httpx.patch(
        f"{DatabricksConfigs.HOST}/api/2.0/account/scim/v2/Groups/{group_id}",
        headers={**auth_headers(), "Content-Type": "application/json"},
        json={
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [{"op": "add", "value": {"members": [{"value": member_id}]}}],
        },
        timeout=30.0,
    )
    raise_for_status_with_body(resp)


def remove_group_member(group_id: str, member_id: str) -> None:
    """Take a principal out of an account-level SCIM group (through the account SCIM proxy, as `add_group_member`)."""
    resp = httpx.patch(
        f"{DatabricksConfigs.HOST}/api/2.0/account/scim/v2/Groups/{group_id}",
        headers={**auth_headers(), "Content-Type": "application/json"},
        json={
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [{"op": "remove", "path": f'members[value eq "{member_id}"]'}],
        },
        timeout=30.0,
    )
    raise_for_status_with_body(resp)


def set_service_principal_active(service_principal_id: str, active: bool) -> None:
    """Activate or deactivate a workspace service principal (the principal stays, it just can't be used while inactive).

    Raises:
        ServicePrincipalNotFoundError: The workspace has no service principal with this id.
    """
    resp = httpx.patch(
        _principal_url(service_principal_id),
        headers={**auth_headers(), "Content-Type": "application/json"},
        json={
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [{"op": "replace", "path": "active", "value": active}],
        },
        timeout=30.0,
    )
    if resp.status_code == 404:
        raise ServicePrincipalNotFoundError(service_principal_id)
    raise_for_status_with_body(resp)
