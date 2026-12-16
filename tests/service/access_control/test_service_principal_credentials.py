import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from domain.access_control.errors import CredentialStoreError, CredentialStoreUncertainError, PrincipalCacheError
from infra.db.service_principals import CachedServicePrincipal
from service.access_control import service_principal_credentials as credentials

EMAIL = "jane@example.com"
NAME = "svc-jane@example.com"
RAW = {
    "id": "sec-1",
    "secret": "dose-abc",
    "secret_hash": "h",
    "status": "ACTIVE",
    "create_time": "2026-12-16T00:00:00Z",
    "update_time": "2026-12-16T00:00:00Z",
    "expire_time": "2027-12-16T00:00:00Z",
}


def cached(expire):
    return CachedServicePrincipal(EMAIL, NAME, "app-1", "sp-1", True, expire)


@pytest.fixture(name="world")
def world_fixture():
    base = "service.access_control.service_principal_credentials"
    with (
        patch(f"{base}.create_secret", autospec=True, return_value=RAW) as create,
        patch(f"{base}.put_secret", autospec=True) as put,
        patch(f"{base}.delete_secret", autospec=True) as delete,
        patch(f"{base}.principal_cache.get", autospec=True, return_value=cached(None)) as get,
        patch(f"{base}.principal_cache.set_credentials_expire_time", autospec=True) as record,
    ):
        yield type("World", (), {"create": create, "put": put, "delete": delete, "get": get, "record": record})


def store(changed_now=False, sp_id="sp-1"):
    return credentials.store_credentials(EMAIL, sp_id, NAME, "app-1", changed_now)


def test_the_secret_is_written_to_the_scope_under_the_display_name_as_json_and_the_expiry_is_recorded(world):
    assert store() is True

    world.create.assert_called_once_with("sp-1")
    scope, key, value = world.put.call_args.args
    assert (scope, key) == ("service-principal-credentials", NAME)
    assert json.loads(value) == {**RAW, "service_account": NAME, "client_id": "app-1", "email": EMAIL}
    world.record.assert_called_once_with(EMAIL, "sp-1", datetime(2027, 12, 16, tzinfo=UTC))


def test_a_principal_created_or_reactivated_now_gets_a_new_secret_even_when_the_recorded_one_is_valid(world):
    world.get.return_value = cached(datetime.now(UTC) + timedelta(days=30))

    assert store(changed_now=True) is True


def test_a_valid_recorded_secret_is_left_alone(world):
    world.get.return_value = cached(datetime.now(UTC) + timedelta(days=30))

    assert store() is False

    world.create.assert_not_called()
    world.put.assert_not_called()


def test_an_expired_recorded_secret_is_replaced(world):
    world.get.return_value = cached(datetime.now(UTC) - timedelta(days=1))

    assert store() is True


def test_an_expiry_recorded_for_another_databricks_id_does_not_count(world):
    world.get.return_value = cached(datetime.now(UTC) + timedelta(days=30))

    assert store(sp_id="sp-2") is True


def test_an_unreadable_pointer_stores_a_new_secret(world):
    world.get.side_effect = PrincipalCacheError("OperationalError")

    assert store() is True


def test_a_failed_write_records_no_expiry_and_lets_the_error_through(world):
    world.put.side_effect = CredentialStoreError("HTTP 403, PERMISSION_DENIED")

    with pytest.raises(CredentialStoreError):
        store()

    world.record.assert_not_called()


def test_a_failed_secret_creation_writes_nothing(world):
    world.create.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError):
        store()

    world.put.assert_not_called()


def test_a_failed_expiry_record_does_not_fail_the_approval(world):
    world.record.side_effect = PrincipalCacheError("OperationalError")

    assert store() is True


def test_the_secret_value_is_never_logged(world, caplog):
    with caplog.at_level("DEBUG"):
        store()

    assert "dose-abc" not in caplog.text


def test_a_secret_that_was_created_but_not_written_is_revoked(world):
    world.put.side_effect = CredentialStoreError("HTTP 403, PERMISSION_DENIED")

    with pytest.raises(CredentialStoreError, match="PERMISSION_DENIED"):
        store()

    world.delete.assert_called_once_with("sp-1", "sec-1")


def test_a_failed_revoke_does_not_hide_the_write_error(world):
    world.put.side_effect = CredentialStoreError("HTTP 403, PERMISSION_DENIED")
    world.delete.side_effect = CredentialStoreError("revoking the secret: HTTP 500")

    with pytest.raises(CredentialStoreError, match="PERMISSION_DENIED"):
        store()


def test_nothing_is_revoked_when_the_secret_could_not_be_created_or_was_stored(world):
    world.create.side_effect = CredentialStoreError("creating the secret: HTTP 429")
    with pytest.raises(CredentialStoreError):
        store()
    world.create.side_effect = None
    store()

    world.delete.assert_not_called()


def test_repeated_failures_leave_no_active_secret_behind(world):
    world.put.side_effect = CredentialStoreError("HTTP 403, PERMISSION_DENIED")
    for _ in range(3):
        with pytest.raises(CredentialStoreError):
            store()

    assert world.create.call_count == world.delete.call_count == 3


def test_a_secret_whose_write_may_have_happened_is_not_revoked(world):
    world.put.side_effect = CredentialStoreUncertainError("ReadTimeout while writing to Databricks")

    with pytest.raises(CredentialStoreUncertainError):
        store()

    world.delete.assert_not_called()
    world.record.assert_not_called()
