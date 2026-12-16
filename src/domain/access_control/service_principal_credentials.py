"""What is stored for a service principal in the credential scope, and when a new secret is needed. Pure: no I/O."""
from datetime import datetime

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CredentialStoreError


def credentials_record(raw: dict, display_name: str, client_id: str, email: str) -> dict:
    """The JSON object stored under the principal's key: the fields of Databricks's reply to a secret creation, then `service_account`
    (the display name), `client_id` (the applicationId) and `email`.

    Raises:
        CredentialStoreError: The reply has no secret, so there is nothing worth storing.
    """
    if not raw.get("secret"):
        raise CredentialStoreError("Databricks created no secret value")
    record = {name: raw.get(name) for name in AccessControlConfigs.CREDENTIAL_REPLY_FIELDS}
    record.update(service_account=display_name, client_id=client_id, email=email)
    return record


def credentials_needed(changed_now: bool, expire_time: datetime | None, now: datetime) -> bool:
    """True when an approval must store a new secret: the principal was created or reactivated by it, none is recorded as stored, or the
    recorded one has expired."""
    return changed_now or expire_time is None or expire_time <= now


def parse_expire_time(raw: object) -> datetime | None:
    """The expiry in Databricks's reply as a timezone-aware time, or None when it is missing or unreadable (recorded as "none stored", so the
    next approval stores a new secret)."""
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None
