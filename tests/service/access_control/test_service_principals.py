from unittest.mock import patch

from service.access_control import service_principals

SP = {"id": "sp-1", "displayName": "svc-jane@example.com", "applicationId": "app-1", "active": True, "groups": []}


def find(returns):
    return patch("service.access_control.service_principals.find_service_principal_by_email", autospec=True, return_value=returns)


def test_a_missing_principal_is_created_and_counts_as_provisioned():
    with find(None), patch("service.access_control.service_principals.create_service_principal", autospec=True, return_value=SP) as create:
        resolved = service_principals.find_or_create_service_principal("jane@example.com")

    create.assert_called_once_with("svc-jane@example.com")
    assert resolved == (SP, True)


def test_an_active_principal_is_left_alone_and_is_not_provisioned_by_this_approval():
    with (
        find(SP),
        patch("service.access_control.service_principals.create_service_principal", autospec=True) as create,
        patch("service.access_control.service_principals.set_service_principal_active", autospec=True) as set_active,
    ):
        resolved = service_principals.find_or_create_service_principal("jane@example.com")

    create.assert_not_called()
    set_active.assert_not_called()
    assert resolved == (SP, False)


def test_an_inactive_principal_is_reactivated_and_counts_as_provisioned():
    with find({**SP, "active": False}), patch("service.access_control.service_principals.set_service_principal_active", autospec=True) as set_active:
        resolved = service_principals.find_or_create_service_principal("jane@example.com")

    set_active.assert_called_once_with("sp-1", True)
    assert resolved.provisioned is True
    assert resolved.sp["active"] is True


def test_add_to_groups_adds_only_the_groups_the_principal_is_not_in_and_skips_unknown_names():
    sp = {**SP, "groups": [{"value": "g-users"}]}
    workspace = [{"displayName": "gpt-users", "id": "g-users"}, {"displayName": "gpt-schwazze-users", "id": "g-sch"}]

    with (
        patch("service.access_control.service_principals.list_scim_resources", autospec=True, return_value=workspace),
        patch("service.access_control.service_principals.add_group_member", autospec=True) as add,
    ):
        service_principals.add_to_groups(sp, ["gpt-users", "gpt-schwazze-users", "ghost"])

    add.assert_called_once_with("g-sch", "sp-1")


def test_deactivate_service_principal_sets_it_inactive():
    with patch("service.access_control.service_principals.set_service_principal_active", autospec=True) as set_active:
        service_principals.deactivate_service_principal("sp-1")

    set_active.assert_called_once_with("sp-1", False)
