import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from domain.access_control.errors import CredentialStoreError, CredentialStoreUncertainError
from infra.clients.databricks.secrets import put_secret

SECRET = "dose-very-secret"


def response(status: int, body=None, text: str = ""):
    resp = MagicMock(status_code=status, is_success=status < 300, text=text)
    resp.json.return_value = body if body is not None else {}
    return resp


def put(resp=None, error=None):
    return patch("infra.clients.databricks.secrets.httpx.post", autospec=True, return_value=resp, side_effect=error)


def test_the_secret_is_written_under_its_scope_and_key():
    with put(response(200)) as post, patch("infra.clients.databricks.secrets.auth_headers", autospec=True, return_value={}):
        put_secret("service-principal-credentials", "svc-jane@example.com", SECRET)

    assert post.call_args.args[0].endswith("/api/2.0/secrets/put")
    assert post.call_args.kwargs["json"] == {"scope": "service-principal-credentials", "key": "svc-jane@example.com", "string_value": SECRET}


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (404, {"error_code": "RESOURCE_DOES_NOT_EXIST", "message": f"scope missing {SECRET}"}, "HTTP 404, RESOURCE_DOES_NOT_EXIST"),
        (403, {"error_code": "PERMISSION_DENIED"}, "HTTP 403, PERMISSION_DENIED"),
        (400, {"error_code": f"bad {SECRET}"}, "HTTP 400"),
        (500, None, "HTTP 500"),
    ],
)
def test_a_refusal_names_only_the_status_and_a_well_formed_error_code(status, body, expected):
    with (
        put(response(status, body, text=f"echo {SECRET}")),
        patch("infra.clients.databricks.secrets.auth_headers", autospec=True, return_value={}),
        pytest.raises(CredentialStoreError) as caught,
    ):
        put_secret("scope", "key", SECRET)

    assert str(caught.value) == expected
    assert SECRET not in str(caught.value)


def test_a_transport_failure_is_a_store_error_that_does_not_carry_the_request():
    with (
        put(error=httpx.ReadTimeout(f"timed out sending {json.dumps(SECRET)}")),
        patch("infra.clients.databricks.secrets.auth_headers", autospec=True, return_value={}),
        pytest.raises(CredentialStoreError) as caught,
    ):
        put_secret("scope", "key", SECRET)

    assert str(caught.value) == "ReadTimeout while writing to Databricks"
    assert SECRET not in str(caught.value)
    assert caught.value.__cause__ is None


@pytest.mark.parametrize(("status", "uncertain"), [(400, False), (403, False), (404, False), (500, True), (503, True)])
def test_only_a_refusal_is_a_definite_failure_and_a_server_error_may_have_stored_the_secret(status, uncertain):
    with (
        put(response(status)),
        patch("infra.clients.databricks.secrets.auth_headers", autospec=True, return_value={}),
        pytest.raises(CredentialStoreError) as caught,
    ):
        put_secret("scope", "key", SECRET)

    assert isinstance(caught.value, CredentialStoreUncertainError) is uncertain


def test_a_transport_failure_may_have_stored_the_secret():
    with (
        put(error=httpx.ReadTimeout("timed out")),
        patch("infra.clients.databricks.secrets.auth_headers", autospec=True, return_value={}),
        pytest.raises(CredentialStoreUncertainError),
    ):
        put_secret("scope", "key", SECRET)
