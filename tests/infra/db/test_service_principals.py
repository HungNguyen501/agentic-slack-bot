from datetime import UTC, datetime
from functools import partial
from unittest.mock import patch

import psycopg
import pytest
from tests.support.db import fake_connect

from domain.access_control.errors import PrincipalCacheError
from infra.db import service_principals

connected = partial(fake_connect, "infra.db.service_principals.connect")
ROW = {
    "email": "jane@example.com",
    "display_name": "svc-jane@example.com",
    "client_id": "app-1",
    "databricks_id": "sp-1",
    "active": True,
    "credentials_expire_time": datetime(2027, 1, 1, tzinfo=UTC),
}


def test_get_returns_the_pointer_and_holds_no_secret_column():
    with connected(fetchone=ROW) as cur:
        found = service_principals.get("jane@example.com")

    assert found == service_principals.CachedServicePrincipal(**ROW)
    sql, params = cur.execute.call_args.args
    assert "WHERE email = %s" in sql
    assert "secret" not in sql
    assert params == ("jane@example.com",)


def test_get_returns_none_when_there_is_no_pointer():
    with connected(fetchone=None):
        assert service_principals.get("jane@example.com") is None


def test_upsert_clears_the_recorded_expiry_when_the_databricks_id_changed():
    with connected() as cur:
        service_principals.upsert("jane@example.com", "svc-jane@example.com", "app-2", "sp-2", True)

    sql, params = cur.execute.call_args.args
    assert "ON CONFLICT (email) DO UPDATE" in sql
    assert "WHEN service_principals.databricks_id = EXCLUDED.databricks_id THEN service_principals.credentials_expire_time ELSE NULL" in sql
    assert params == ("jane@example.com", "svc-jane@example.com", "app-2", "sp-2", True)


def test_set_active_updates_the_row_of_that_email():
    with connected() as cur:
        service_principals.set_active("jane@example.com", False)

    assert cur.execute.call_args.args == ("UPDATE service_principals SET active = %s WHERE email = %s", (False, "jane@example.com"))


def test_the_expiry_is_recorded_only_for_the_principal_it_was_stored_for():
    expire = datetime(2027, 1, 1, tzinfo=UTC)
    with connected() as cur:
        service_principals.set_credentials_expire_time("jane@example.com", "sp-1", expire)

    sql, params = cur.execute.call_args.args
    assert "AND databricks_id = %s" in sql
    assert params == (expire, "jane@example.com", "sp-1")


def test_delete_removes_the_row_of_that_email():
    with connected() as cur:
        service_principals.delete("jane@example.com")

    assert cur.execute.call_args.args == ("DELETE FROM service_principals WHERE email = %s", ("jane@example.com",))


@pytest.mark.parametrize(
    "call",
    [
        lambda: service_principals.get("a@b.com"),
        lambda: service_principals.upsert("a@b.com", "svc-a@b.com", "app", "sp", True),
        lambda: service_principals.set_active("a@b.com", False),
        lambda: service_principals.set_credentials_expire_time("a@b.com", "sp", None),
        lambda: service_principals.delete("a@b.com"),
    ],
)
def test_a_database_failure_is_a_cache_error(call):
    with connected() as cur:
        cur.execute.side_effect = psycopg.OperationalError("down")
        with pytest.raises(PrincipalCacheError):
            call()


def test_every_query_runs_after_the_statement_and_lock_timeouts_are_set_for_its_transaction():
    with connected() as cur:
        service_principals.delete("jane@example.com")

    first, last = cur.execute.call_args_list[0], cur.execute.call_args_list[-1]
    assert "set_config('statement_timeout'" in first.args[0]
    assert "set_config('lock_timeout'" in first.args[0]
    assert first.args[1] == ("5000", "3000")
    assert last.args[0].startswith("DELETE")


def test_a_query_cancelled_by_a_timeout_is_a_cache_error():
    with connected() as cur:
        cur.execute.side_effect = [None, psycopg.errors.LockNotAvailable("lock timeout")]
        with pytest.raises(PrincipalCacheError):
            service_principals.upsert("a@b.com", "svc-a@b.com", "app", "sp", True)


def test_the_pointer_gives_up_on_a_connection_that_does_not_open():
    with (
        patch("infra.db.service_principals.connect", autospec=True, side_effect=psycopg.OperationalError("timeout")) as connect,
        pytest.raises(PrincipalCacheError),
    ):
        service_principals.get("jane@example.com")

    connect.assert_called_once_with(5)
