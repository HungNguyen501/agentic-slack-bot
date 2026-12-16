from datetime import UTC, datetime, timedelta

import pytest

from domain.access_control.errors import CredentialStoreError
from domain.access_control.service_principal_credentials import credentials_needed, credentials_record, parse_expire_time

RAW = {
    "id": "sec-1",
    "secret": "dose-abc",
    "secret_hash": "hash",
    "status": "ACTIVE",
    "create_time": "2026-12-16T00:00:00Z",
    "update_time": "2026-12-16T00:00:00Z",
    "expire_time": "2027-12-16T00:00:00Z",
    "unrelated": "dropped",
}
NOW = datetime(2026, 12, 16, tzinfo=UTC)


def test_the_record_holds_the_ten_fields_in_the_order_of_databricks_reply_then_the_three_the_bot_adds():
    record = credentials_record(RAW, "svc-jane@example.com", "app-1", "jane@example.com")

    assert list(record) == [
        "id", "secret", "secret_hash", "status", "create_time", "update_time", "expire_time", "service_account", "client_id", "email",
    ]
    assert record["service_account"] == "svc-jane@example.com"
    assert record["client_id"] == "app-1"
    assert record["email"] == "jane@example.com"
    assert record["secret"] == "dose-abc"


def test_a_reply_without_a_secret_is_refused_and_the_error_does_not_carry_the_reply():
    with pytest.raises(CredentialStoreError) as caught:
        credentials_record({**RAW, "secret": ""}, "svc-jane@example.com", "app-1", "jane@example.com")

    assert "hash" not in str(caught.value)


@pytest.mark.parametrize(
    ("changed_now", "expire_time", "needed"),
    [
        (True, NOW + timedelta(days=30), True),
        (False, None, True),
        (False, NOW - timedelta(seconds=1), True),
        (False, NOW, True),
        (False, NOW + timedelta(seconds=1), False),
    ],
)
def test_a_secret_is_needed_when_the_principal_changed_none_is_recorded_or_the_recorded_one_has_expired(changed_now, expire_time, needed):
    assert credentials_needed(changed_now, expire_time, NOW) is needed


@pytest.mark.parametrize("raw", [None, "", "tomorrow", 12, "2027-12-16T00:00:00"])
def test_an_expiry_that_is_missing_or_unreadable_is_none(raw):
    assert parse_expire_time(raw) is None


def test_an_expiry_with_a_zone_is_read():
    assert parse_expire_time("2027-12-16T00:00:00Z") == datetime(2027, 12, 16, tzinfo=UTC)
