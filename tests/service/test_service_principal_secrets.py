import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet

from domain.access_control.errors import AccessControlRequestError
from infra.db.access_request_categories import AccessRequestCategory
from infra.db.service_principal_secrets import ServicePrincipalSecret
from service import service_principal_secrets as secrets_service
from shared import crypto

EMAIL = "svc@example.com"
SP = {"id": "123", "displayName": f"svc-{EMAIL}", "applicationId": "client-1"}
CATEGORY = AccessRequestCategory(id="c1", bot_id="bot-a", request_type="service_principal_secret", channel_ids=["C1"], reviewers=["UREV"])
NOW = datetime.now(UTC)
RAW = {
    "id": "s1",
    "secret": "plaintext",
    "secret_hash": "h",
    "status": "ACTIVE",
    "create_time": NOW.isoformat(),
    "update_time": NOW.isoformat(),
    "expire_time": (NOW + timedelta(days=30)).isoformat(),
}


def _cached(status="ACTIVE", expires=None):
    return ServicePrincipalSecret(
        id="1",
        service_account=f"svc-{EMAIL}",
        client_id="client-1",
        email=EMAIL,
        dbx_secret_id="s0",
        secret_hash="h0",
        secret_encrypted=crypto.encrypt("cached-plaintext"),
        status=status,
        dbx_create_time=NOW,
        dbx_update_time=NOW,
        dbx_expire_time=expires or NOW + timedelta(days=5),
        requested_by="UREV",
        created_at=NOW,
        updated_at=NOW,
    )


@pytest.fixture(autouse=True)
def fernet(monkeypatch):
    monkeypatch.setattr(crypto, "_fernet", Fernet(Fernet.generate_key()))


@pytest.fixture
def deps():
    with (
        patch("service.service_principal_secrets.get_access_request_category", autospec=True, return_value=CATEGORY) as category,
        patch("service.service_principal_secrets.principals", autospec=True) as principals,
        patch("service.service_principal_secrets.get_cached_secret", autospec=True, return_value=None) as cached,
        patch("service.service_principal_secrets.upsert_secret", autospec=True) as upsert,
        patch("service.service_principal_secrets.databricks", autospec=True) as databricks,
        patch("service.service_principal_secrets.redis_client", autospec=True) as redis_client,
    ):
        principals.find_service_principal_by_email.return_value = SP
        databricks.create_secret.return_value = RAW
        yield {"principals": principals, "category": category, "cached": cached, "upsert": upsert, "databricks": databricks, "redis": redis_client}


def issue(user_id="UREV", channel="C1"):
    return secrets_service.issue_secret_link(EMAIL, user_id, channel, "bot-a")


def test_a_channel_outside_the_category_is_refused_before_anything_is_looked_up(deps):
    with pytest.raises(AccessControlRequestError, match="isn't available in this channel"):
        issue(channel="C-OTHER")

    deps["databricks"].create_secret.assert_not_called()


def test_a_requester_who_is_not_a_reviewer_is_refused(deps):
    with pytest.raises(AccessControlRequestError, match="only configured reviewers"):
        issue(user_id="USTRANGER")


def test_a_missing_service_principal_is_refused_without_minting(deps):
    deps["principals"].find_service_principal_by_email.return_value = None

    with pytest.raises(AccessControlRequestError, match="No service principal found"):
        issue()

    deps["databricks"].create_secret.assert_not_called()


def test_a_new_secret_is_minted_cached_encrypted_and_handed_over_once(deps):
    text = issue()

    deps["databricks"].create_secret.assert_called_once_with("123")
    cached = deps["upsert"].call_args.kwargs
    assert cached["email"] == EMAIL and cached["requested_by"] == "UREV"
    assert crypto.decrypt(cached["secret_encrypted"]) == "plaintext"
    key, payload = deps["redis"].set.call_args.args
    assert key.startswith("secret_link:") and key.removeprefix("secret_link:") in text
    assert '"secret": "plaintext"' in payload


def test_a_still_valid_cached_secret_is_reused_without_minting(deps):
    deps["cached"].return_value = _cached()

    issue()

    deps["databricks"].create_secret.assert_not_called()
    assert '"secret": "cached-plaintext"' in deps["redis"].set.call_args.args[1]


def test_the_cached_and_the_minted_link_payloads_have_the_same_keys(deps):
    issue()
    minted = json.loads(deps["redis"].set.call_args.args[1])
    deps["cached"].return_value = _cached()
    issue()
    reused = json.loads(deps["redis"].set.call_args.args[1])

    assert minted.keys() == reused.keys()


@pytest.mark.parametrize("stale", [{"status": "EXPIRED"}, {"expires": NOW - timedelta(days=1)}], ids=["inactive", "expired"])
def test_a_cached_secret_that_is_not_active_and_unexpired_is_replaced(deps, stale):
    deps["cached"].return_value = _cached(**stale)

    issue()

    deps["databricks"].create_secret.assert_called_once()


def test_a_minting_failure_is_reported_to_the_requester(deps):
    deps["databricks"].create_secret.side_effect = RuntimeError("quota")

    with pytest.raises(AccessControlRequestError, match="Error generating a secret"):
        issue()

    deps["redis"].set.assert_not_called()
