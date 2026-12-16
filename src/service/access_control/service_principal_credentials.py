"""Store a service principal's credentials in the Databricks secret scope when an approval needs a new secret (RFC-011).

The secret is created, written to the scope and forgotten: it is never returned, logged, saved in Supabase or shown to anyone.
"""
import json
import logging
from datetime import UTC, datetime

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CredentialStoreError, CredentialStoreUncertainError, PrincipalCacheError
from domain.access_control.service_principal_credentials import credentials_needed, credentials_record, parse_expire_time
from infra.clients.databricks import create_secret, delete_secret, put_secret
from infra.db import service_principals as principal_cache

log = logging.getLogger("service.access_control.service_principal_credentials")


def store_credentials(email: str, service_principal_id: str, display_name: str, client_id: str, changed_now: bool) -> bool:
    """Create a secret and overwrite the principal's key in the scope, when the principal was just created or reactivated, no secret is
    recorded as stored, or the recorded one has expired.

    Returns:
        True when a secret was stored, False when the recorded one is still valid.

    Raises:
        CredentialStoreError: The secret could not be created or written; nothing is recorded, so a retry stores one. A secret that was
            created and refused by the scope is revoked (best effort), so repeated failures do not pile up active secrets on the principal; one whose
            write may have happened (`CredentialStoreUncertainError`) is left valid.
    """
    try:
        cached = principal_cache.get(email)
    except PrincipalCacheError:
        log.warning("Could not read the recorded credential expiry of %s; storing a new secret", display_name)
        cached = None
    expire_time = cached.credentials_expire_time if cached and cached.databricks_id == service_principal_id else None
    if not credentials_needed(changed_now, expire_time, datetime.now(UTC)):
        return False

    raw = create_secret(service_principal_id)
    try:
        record = credentials_record(raw, display_name, client_id, email)
        put_secret(AccessControlConfigs.CREDENTIAL_SCOPE, display_name, json.dumps(record))
    except CredentialStoreUncertainError:
        # The key may already hold this secret: revoking it could leave the scope pointing at a dead credential. It is left valid; the retry
        # stores another and overwrites the key.
        raise
    except CredentialStoreError:
        _revoke_unstored(service_principal_id, raw.get("id"), display_name)
        raise
    log.info("Stored credentials of %s in scope %s (expires %s)", display_name, AccessControlConfigs.CREDENTIAL_SCOPE, record["expire_time"])
    try:
        principal_cache.set_credentials_expire_time(email, service_principal_id, parse_expire_time(record["expire_time"]))
    except PrincipalCacheError:
        log.warning("Could not record the credential expiry of %s; the next approval stores a new secret", display_name)
    return True


def _revoke_unstored(service_principal_id: str, secret_id: object, display_name: str) -> None:
    """Revoke the secret that was just created and never reached the scope; a failure is logged, the caller's error is the one that matters."""
    if not isinstance(secret_id, str) or not secret_id:
        return
    try:
        delete_secret(service_principal_id, secret_id)
    except CredentialStoreError as exc:
        log.warning("Could not revoke the unstored secret %s of %s: %s", secret_id, display_name, exc)
