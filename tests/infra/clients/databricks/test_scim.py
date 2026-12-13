from unittest.mock import MagicMock, patch

import pytest

from infra.clients.databricks.scim import list_scim_resources, set_service_principal_active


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
