from unittest.mock import MagicMock, patch

import httpx
import pytest

from domain.access_control.errors import CredentialStoreError
from infra.clients.databricks.service_principal_secrets import create_secret, delete_secret

BODY = "dose-leaked-in-a-body"


def sent(resp=None, error=None):
    return patch("infra.clients.databricks.service_principal_secrets.httpx.request", autospec=True, return_value=resp, side_effect=error)


@pytest.fixture(autouse=True)
def _headers():
    with patch("infra.clients.databricks.service_principal_secrets.auth_headers", autospec=True, return_value={}):
        yield


def response(status):
    resp = MagicMock(status_code=status, is_success=status < 300, text=BODY)
    resp.json.return_value = {"id": "sec-1", "secret": "dose-abc"}
    return resp


def test_a_secret_is_created_for_that_service_principal_and_the_reply_is_returned():
    with sent(response(200)) as request:
        assert create_secret("sp-1") == {"id": "sec-1", "secret": "dose-abc"}

    assert request.call_args.args[0] == "POST"
    assert request.call_args.args[1].endswith("/servicePrincipals/sp-1/credentials/secrets")


def test_a_secret_is_revoked_by_its_id():
    with sent(response(200)) as request:
        delete_secret("sp-1", "sec-1")

    assert request.call_args.args[0] == "DELETE"
    assert request.call_args.args[1].endswith("/servicePrincipals/sp-1/credentials/secrets/sec-1")


@pytest.mark.parametrize("call", [lambda: create_secret("sp-1"), lambda: delete_secret("sp-1", "sec-1")])
def test_a_refusal_names_only_the_action_and_the_status(call):
    with sent(response(403)), pytest.raises(CredentialStoreError) as caught:
        call()

    assert "HTTP 403" in str(caught.value)
    assert BODY not in str(caught.value)


@pytest.mark.parametrize("call", [lambda: create_secret("sp-1"), lambda: delete_secret("sp-1", "sec-1")])
def test_a_transport_failure_is_a_store_error_that_names_the_error_type(call):
    with sent(error=httpx.ReadTimeout("timed out")), pytest.raises(CredentialStoreError, match="ReadTimeout"):
        call()
