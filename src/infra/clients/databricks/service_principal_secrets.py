"""Databricks OAuth secret generation for service principals.

The `/api/2.0/accounts/servicePrincipals/{id}/credentials/secrets` path looks
account-scoped but is a workspace-level proxy — it's called against the workspace
host with the workspace PAT, same as every other call in this package (verified
against the databricks-sdk-py source for ServicePrincipalSecretsProxyAPI, since
Databricks' own docs pages for this endpoint were unreliable). No account-level
credentials are needed.
"""
import httpx

from domain.access_control.errors import CredentialStoreError

from .client import DatabricksConfigs, auth_headers


def _secrets_url(service_principal_id: str) -> str:
    return f"{DatabricksConfigs.HOST}/api/2.0/accounts/servicePrincipals/{service_principal_id}/credentials/secrets"


def _request(method: str, url: str, action: str, **kwargs) -> httpx.Response:
    """Send the request; a refusal or a transport failure is a `CredentialStoreError` that names the action and the status or error type only,
    so no response body or request detail reaches a reply or a log."""
    try:
        resp = httpx.request(method, url, headers={**auth_headers(), "Content-Type": "application/json"}, timeout=30.0, **kwargs)
    except httpx.HTTPError as exc:
        raise CredentialStoreError(f"{action}: {type(exc).__name__}") from None
    if not resp.is_success:
        raise CredentialStoreError(f"{action}: HTTP {resp.status_code}")
    return resp


def create_secret(service_principal_id: str) -> dict:
    """Create a new OAuth client secret for a service principal.

    Args:
        service_principal_id: The SCIM `id` of the service principal (not applicationId).

    Returns:
        Raw response: id, secret, secret_hash, status, create_time, update_time, expire_time.
        `secret` is only ever present in this create response — Databricks never returns
        a secret's plaintext value again after this call.

    Raises:
        CredentialStoreError: Databricks refused or could not be reached.
    """
    return _request("POST", _secrets_url(service_principal_id), "creating the secret", json={}).json()


def delete_secret(service_principal_id: str, secret_id: str) -> None:
    """Revoke one secret of a service principal.

    Raises:
        CredentialStoreError: Databricks refused or could not be reached.
    """
    _request("DELETE", f"{_secrets_url(service_principal_id)}/{secret_id}", "revoking the secret")
