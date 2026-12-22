from unittest.mock import MagicMock, patch

import httpx
import pytest

from domain.access_control.errors import ServicePrincipalNotFoundError
from infra.clients.databricks.scim import get_service_principal, list_scim_resources, remove_group_member, set_service_principal_active


def test_list_scim_resources_passes_the_timeout_to_every_page_request():
    page = MagicMock()
    page.json.return_value = {"Resources": [{"displayName": "gpt-users"}], "totalResults": 1}

    with patch("infra.clients.databricks.scim.httpx.get", autospec=True, return_value=page) as get:
        resources = list_scim_resources("Groups", timeout=3.5)

    assert resources == [{"displayName": "gpt-users"}]
    assert get.call_args.kwargs["timeout"] == 3.5


@pytest.mark.parametrize("active", [True, False])
def test_set_service_principal_active_replaces_the_active_flag_of_that_principal(active):
    with (
        patch("infra.clients.databricks.scim.httpx.patch", autospec=True) as patch_request,
        patch("infra.clients.databricks.scim.auth_headers", autospec=True, return_value={}),
    ):
        set_service_principal_active("sp-1", active)

    assert patch_request.call_args.args[0].endswith("/ServicePrincipals/sp-1")
    assert patch_request.call_args.kwargs["json"]["Operations"] == [{"op": "replace", "path": "active", "value": active}]


def test_set_service_principal_active_says_so_when_the_principal_no_longer_exists():
    with (
        patch("infra.clients.databricks.scim.httpx.patch", autospec=True, return_value=MagicMock(status_code=404)),
        patch("infra.clients.databricks.scim.auth_headers", autospec=True, return_value={}),
        pytest.raises(ServicePrincipalNotFoundError),
    ):
        set_service_principal_active("sp-gone", False)


def test_list_scim_resources_stops_when_the_whole_listing_runs_past_its_time_budget():
    page = MagicMock()
    page.json.return_value = {"Resources": [{"displayName": "g"}], "totalResults": 10**6}

    with (
        patch("infra.clients.databricks.scim.httpx.get", autospec=True, return_value=page) as get,
        patch("infra.clients.databricks.scim.time.monotonic", autospec=True, side_effect=[0.0, 1.0, 10.0]),
        pytest.raises(httpx.ReadTimeout, match="took longer than 5"),
    ):
        list_scim_resources("Groups", timeout=30.0, total_timeout=5.0)

    assert get.call_count == 1
    assert get.call_args.kwargs["timeout"] == 4.0


def test_get_service_principal_reads_that_principal_by_id():
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"id": "sp-1", "active": False}

    with (
        patch("infra.clients.databricks.scim.httpx.get", autospec=True, return_value=resp) as get,
        patch("infra.clients.databricks.scim.auth_headers", autospec=True, return_value={}),
    ):
        sp = get_service_principal("sp-1")

    assert sp == {"id": "sp-1", "active": False}
    assert get.call_args.args[0].endswith("/ServicePrincipals/sp-1")


def test_get_service_principal_says_so_when_the_principal_no_longer_exists():
    with (
        patch("infra.clients.databricks.scim.httpx.get", autospec=True, return_value=MagicMock(status_code=404)),
        patch("infra.clients.databricks.scim.auth_headers", autospec=True, return_value={}),
        pytest.raises(ServicePrincipalNotFoundError),
    ):
        get_service_principal("sp-gone")


def test_remove_group_member_removes_only_that_member_through_the_account_proxy():
    with (
        patch("infra.clients.databricks.scim.httpx.patch", autospec=True) as patch_request,
        patch("infra.clients.databricks.scim.auth_headers", autospec=True, return_value={}),
    ):
        remove_group_member("g-1", "sp-1")

    assert "/account/scim/v2/Groups/g-1" in patch_request.call_args.args[0]
    assert patch_request.call_args.kwargs["json"]["Operations"] == [{"op": "remove", "path": 'members[value eq "sp-1"]'}]
