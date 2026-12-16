from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from domain.access_control.errors import CredentialStoreError
from infra.db.service_principals import CachedServicePrincipal
from service.access_control import service_principal_credentials as credentials
from service.access_control import service_principals

EMAIL = "jane@example.com"
NAME = "svc-jane@example.com"
RAW = {"id": "s", "secret": "dose-abc", "secret_hash": "h", "status": "ACTIVE", "create_time": "c", "update_time": "u", "expire_time": "2099-01-01T00:00:00Z"}


class FakePointer:
    """The pointer table in memory, as `infra.db.service_principals` would keep it."""

    def __init__(self, row):
        self.row = row

    def get(self, email):
        return self.row

    def upsert(self, email, display_name, client_id, databricks_id, active):
        expire = self.row.credentials_expire_time if self.row and self.row.databricks_id == databricks_id else None
        self.row = CachedServicePrincipal(email, display_name, client_id, databricks_id, active, expire)

    def set_credentials_expire_time(self, email, databricks_id, expire_time):
        if self.row and self.row.databricks_id == databricks_id:
            self.row = CachedServicePrincipal(**{**self.row.__dict__, "credentials_expire_time": expire_time})

    def delete(self, email):
        self.row = None


def test_a_failed_write_after_a_reactivation_is_stored_again_by_the_retry_even_though_the_old_expiry_was_still_valid():
    inactive = {"id": "sp-1", "displayName": NAME, "applicationId": "app-1", "active": False, "groups": []}
    still_valid = datetime.now(UTC) + timedelta(days=200)
    pointer = FakePointer(CachedServicePrincipal(EMAIL, NAME, "app-1", "sp-1", False, still_valid))
    principals = {"sp": inactive}

    def activate(sp_id, active):
        principals["sp"] = {**principals["sp"], "active": active}

    with (
        patch.multiple(
            "infra.db.service_principals",
            get=pointer.get,
            upsert=pointer.upsert,
            set_credentials_expire_time=pointer.set_credentials_expire_time,
            delete=pointer.delete,
        ),
        patch("service.access_control.service_principals.get_service_principal", autospec=True, side_effect=lambda _id: principals["sp"]),
        patch("service.access_control.service_principals.set_service_principal_active", autospec=True, side_effect=activate),
        patch("service.access_control.service_principal_credentials.create_secret", autospec=True, return_value=RAW),
        patch("service.access_control.service_principal_credentials.put_secret", autospec=True) as put,
    ):
        # First approval: the principal is reactivated, then the scope refuses the write.
        sp = service_principals.find_or_create_service_principal(EMAIL, MagicMock())
        put.side_effect = CredentialStoreError("HTTP 403, PERMISSION_DENIED")
        with pytest.raises(CredentialStoreError):
            credentials.store_credentials(EMAIL, sp["id"], NAME, "app-1", changed_now=True)

        # The retry finds the principal active (nothing changed now) and must still store a new secret.
        put.side_effect = None
        sp = service_principals.find_or_create_service_principal(EMAIL, MagicMock())
        stored = credentials.store_credentials(EMAIL, sp["id"], NAME, "app-1", changed_now=False)

    assert stored is True
    assert put.call_count == 2
