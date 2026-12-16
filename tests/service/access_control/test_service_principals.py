from unittest.mock import MagicMock, patch

import pytest

from domain.access_control.errors import ServicePrincipalNotFoundError
from service.access_control import service_principals

SP = {"id": "sp-1", "displayName": "svc-jane@example.com", "applicationId": "app-1", "active": True, "groups": []}


def find(returns):
    return patch("service.access_control.service_principals.find_service_principal_by_email", autospec=True, return_value=returns)


def test_a_missing_principal_is_recorded_as_about_to_be_made_and_then_created():
    calls = []
    before = MagicMock(side_effect=lambda: calls.append("before"))

    def create(name):
        calls.append("create")
        return SP

    with find(None), patch("service.access_control.service_principals.create_service_principal", autospec=True, side_effect=create):
        sp = service_principals.find_or_create_service_principal("jane@example.com", before)

    assert sp == SP
    assert calls == ["before", "create"]


def test_an_active_principal_is_left_alone_and_nothing_is_recorded():
    before = MagicMock()
    with (
        find(SP),
        patch("service.access_control.service_principals.create_service_principal", autospec=True) as create,
        patch("service.access_control.service_principals.set_service_principal_active", autospec=True) as set_active,
    ):
        sp = service_principals.find_or_create_service_principal("jane@example.com", before)

    create.assert_not_called()
    set_active.assert_not_called()
    before.assert_not_called()
    assert sp == SP


def test_an_inactive_principal_is_recorded_as_about_to_be_made_and_then_reactivated():
    calls = []
    before = MagicMock(side_effect=lambda: calls.append("before"))

    with (
        find({**SP, "active": False}),
        patch("service.access_control.service_principals.set_service_principal_active", autospec=True, side_effect=lambda *a: calls.append("activate")) as set_active,
    ):
        sp = service_principals.find_or_create_service_principal("jane@example.com", before)

    set_active.assert_called_once_with("sp-1", True)
    assert calls == ["before", "activate"]
    assert sp["active"] is True


def test_a_failure_of_the_record_stops_the_change():
    before = MagicMock(side_effect=RuntimeError("db down"))

    with (
        find(None),
        patch("service.access_control.service_principals.create_service_principal", autospec=True) as create,
        pytest.raises(RuntimeError),
    ):
        service_principals.find_or_create_service_principal("jane@example.com", before)

    create.assert_not_called()


def test_add_to_groups_adds_only_the_groups_the_principal_is_not_in_and_skips_unknown_names():
    sp = {**SP, "groups": [{"value": "g-users"}]}
    workspace = [{"displayName": "gpt-users", "id": "g-users"}, {"displayName": "gpt-schwazze-users", "id": "g-sch"}]

    with (
        patch("service.access_control.service_principals.list_scim_resources", autospec=True, return_value=workspace),
        patch("service.access_control.service_principals.add_group_member", autospec=True) as add,
    ):
        service_principals.add_to_groups(sp, ["gpt-users", "gpt-schwazze-users", "ghost"])

    add.assert_called_once_with("g-sch", "sp-1")


def test_deactivating_a_principal_an_administrator_deleted_is_not_an_error():
    with patch(
        "service.access_control.service_principals.set_service_principal_active", autospec=True, side_effect=ServicePrincipalNotFoundError("sp-1")
    ):
        service_principals.deactivate_service_principal("sp-1")


def test_deactivate_service_principal_sets_it_inactive():
    with patch("service.access_control.service_principals.set_service_principal_active", autospec=True) as set_active:
        service_principals.deactivate_service_principal("sp-1")

    set_active.assert_called_once_with("sp-1", False)
