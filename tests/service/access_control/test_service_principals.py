from unittest.mock import MagicMock, patch

import httpx
import pytest

from domain.access_control.errors import GroupRollbackError, PrincipalCacheError, ServicePrincipalNotFoundError
from infra.db.service_principals import CachedServicePrincipal
from service.access_control import service_principals
from service.access_control.principals import _match_service_principal

BASE = "service.access_control.service_principals"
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
        added = service_principals.add_to_groups(sp, ["gpt-users", "gpt-schwazze-users", "ghost"])

    add.assert_called_once_with("g-sch", "sp-1")
    assert added == {"gpt-schwazze-users": "g-sch"}


def test_remove_from_groups_takes_off_every_group_it_can_and_names_the_ones_it_could_not():
    def remove(group_id, member_id):
        if group_id == "g-1":
            raise httpx.ReadTimeout("slow")

    with patch("service.access_control.service_principals.remove_group_member", autospec=True, side_effect=remove) as gone:
        failed = service_principals.remove_from_groups("sp-1", {"a": "g-1", "b": "g-2"})

    assert failed == ["a"]
    assert [c.args for c in gone.call_args_list] == [("g-1", "sp-1"), ("g-2", "sp-1")]


def test_deactivating_a_principal_an_administrator_deleted_is_not_an_error():
    with patch(
        "service.access_control.service_principals.set_service_principal_active", autospec=True, side_effect=ServicePrincipalNotFoundError("sp-1")
    ):
        service_principals.deactivate_service_principal("sp-1")


def test_deactivate_service_principal_sets_it_inactive():
    with patch("service.access_control.service_principals.set_service_principal_active", autospec=True) as set_active:
        service_principals.deactivate_service_principal("sp-1")

    set_active.assert_called_once_with("sp-1", False)


@pytest.fixture(name="pointer", autouse=True)
def pointer_fixture():
    """The Supabase pointer, stubbed (no pointer recorded unless a test says so)."""
    with (
        patch(f"{BASE}.principal_cache.get", autospec=True, return_value=None) as get,
        patch(f"{BASE}.principal_cache.upsert", autospec=True) as upsert,
        patch(f"{BASE}.principal_cache.delete", autospec=True) as delete,
        patch(f"{BASE}.principal_cache.set_active", autospec=True) as set_active,
        patch(f"{BASE}.principal_cache.set_credentials_expire_time", autospec=True) as set_expiry,
        patch(f"{BASE}.get_service_principal", autospec=True, return_value=SP) as by_id,
    ):
        yield type("Pointer", (), {"get": get, "upsert": upsert, "delete": delete, "set_active": set_active, "set_expiry": set_expiry, "by_id": by_id})


def pointing_at(databricks_id="sp-1"):
    return CachedServicePrincipal("jane@example.com", "svc-jane@example.com", "app-1", databricks_id, True, None)


def test_a_recorded_pointer_reads_the_principal_by_id_and_skips_the_listing(pointer):
    pointer.get.return_value = pointing_at()

    with find(None) as listing:
        sp = service_principals.find_or_create_service_principal("jane@example.com", MagicMock())

    assert sp == SP
    pointer.by_id.assert_called_once_with("sp-1")
    listing.assert_not_called()


def test_a_deleted_principal_drops_the_pointer_and_falls_back_to_the_listing(pointer):
    pointer.get.return_value = pointing_at("sp-gone")
    pointer.by_id.side_effect = ServicePrincipalNotFoundError("sp-gone")

    with find(SP) as listing:
        sp = service_principals.find_or_create_service_principal("jane@example.com", MagicMock())

    assert sp == SP
    pointer.delete.assert_called_once_with("jane@example.com")
    listing.assert_called_once()


def test_a_pointer_to_a_principal_with_another_name_is_dropped(pointer):
    pointer.get.return_value = pointing_at()
    pointer.by_id.return_value = {**SP, "displayName": "svc-someone-else@example.com"}

    with find(SP):
        service_principals.find_or_create_service_principal("jane@example.com", MagicMock())

    pointer.delete.assert_called_once_with("jane@example.com")


def test_a_pointer_to_a_principal_with_an_older_name_is_not_trusted_alone_and_the_listing_decides(pointer):
    legacy = {**SP, "displayName": "svc-svc-jane@example.com"}
    canonical = {**SP, "id": "sp-2", "applicationId": "app-2"}
    pointer.get.return_value = CachedServicePrincipal("svc-jane@example.com", "svc-svc-jane@example.com", "app-1", "sp-1", True, None)
    pointer.by_id.return_value = legacy

    with find(canonical) as listing:
        sp = service_principals.find_or_create_service_principal("svc-jane@example.com", MagicMock())

    assert sp == canonical
    listing.assert_called_once()
    pointer.delete.assert_not_called()


def test_an_unreadable_pointer_falls_back_to_the_listing(pointer):
    pointer.get.side_effect = PrincipalCacheError("OperationalError")

    with find(SP):
        sp = service_principals.find_or_create_service_principal("jane@example.com", MagicMock())

    assert sp == SP
    pointer.by_id.assert_not_called()


def test_the_principal_found_created_or_reactivated_is_recorded_in_the_pointer(pointer):
    inactive = {**SP, "active": False}
    with find(inactive), patch(f"{BASE}.set_service_principal_active", autospec=True):
        service_principals.find_or_create_service_principal("jane@example.com", MagicMock())

    pointer.upsert.assert_called_once_with("jane@example.com", "svc-jane@example.com", "app-1", "sp-1", True)


def test_a_failed_pointer_write_does_not_fail_the_approval(pointer):
    pointer.upsert.side_effect = PrincipalCacheError("OperationalError")

    with find(SP):
        sp = service_principals.find_or_create_service_principal("jane@example.com", MagicMock())

    assert sp == SP


def test_remember_inactive_marks_the_pointer_and_survives_a_database_failure(pointer):
    service_principals.remember_inactive("jane@example.com")
    pointer.set_active.assert_called_once_with("jane@example.com", False)

    pointer.set_active.side_effect = PrincipalCacheError("OperationalError")
    service_principals.remember_inactive("jane@example.com")


def test_a_reactivated_principal_has_its_recorded_credential_expiry_cleared_before_it_is_reactivated(pointer):
    order = []
    pointer.set_expiry.side_effect = lambda *a: order.append(("clear", a))
    inactive = {**SP, "active": False}

    with (
        find(inactive),
        patch(f"{BASE}.set_service_principal_active", autospec=True, side_effect=lambda *a: order.append(("activate", a))),
    ):
        service_principals.find_or_create_service_principal("jane@example.com", MagicMock())

    assert order == [("clear", ("jane@example.com", "sp-1", None)), ("activate", ("sp-1", True))]


def test_a_reactivation_whose_expiry_cannot_be_cleared_changes_nothing(pointer):
    pointer.set_expiry.side_effect = PrincipalCacheError("OperationalError")
    inactive = {**SP, "active": False}

    with find(inactive), patch(f"{BASE}.set_service_principal_active", autospec=True) as activate, pytest.raises(PrincipalCacheError):
        service_principals.find_or_create_service_principal("jane@example.com", MagicMock())

    activate.assert_not_called()


def test_an_active_principal_keeps_its_recorded_credential_expiry(pointer):
    with find(SP):
        service_principals.find_or_create_service_principal("jane@example.com", MagicMock())

    pointer.set_expiry.assert_not_called()


def test_an_email_that_starts_with_svc_makes_a_principal_named_like_the_email():
    with find(None), patch("service.access_control.service_principals.create_service_principal", autospec=True, return_value=SP) as create:
        service_principals.find_or_create_service_principal("svc-jane@example.com", MagicMock())

    create.assert_called_once_with("svc-jane@example.com")


@pytest.mark.parametrize(
    ("email", "display_name", "matches"),
    [
        ("jane@example.com", "svc-jane@example.com", True),
        ("jane@example.com", "jane@example.com", True),
        ("svc-jane@example.com", "svc-jane@example.com", True),
        ("svc-jane@example.com", "SVC-Jane@Example.com", True),
        ("svc-jane@example.com", "svc-svc-jane@example.com", True),
        ("svc-jane@example.com", "jane@example.com", False),
    ],
    ids=["person", "person-named-without-prefix", "svc-email", "svc-email-any-case", "svc-email-made-before-the-fix", "svc-email-other-principal"],
)
def test_a_principal_is_found_by_the_name_its_email_gives(email, display_name, matches):
    found = _match_service_principal(email, [{"displayName": display_name, "id": "sp-9"}])

    assert (found is not None) is matches


def test_with_the_canonical_and_an_older_principal_both_listed_the_canonical_one_wins_whatever_the_order():
    legacy = {"id": "sp-1", "displayName": "svc-svc-jane@example.com"}
    canonical = {"id": "sp-2", "displayName": "svc-jane@example.com"}

    assert _match_service_principal("svc-jane@example.com", [legacy, canonical]) == canonical
    assert _match_service_principal("svc-jane@example.com", [canonical, legacy]) == canonical
    assert _match_service_principal("svc-jane@example.com", [legacy]) == legacy
    assert _match_service_principal("jane@example.com", [{"id": "sp-3", "displayName": "jane@example.com"}, canonical]) == canonical


def test_add_to_groups_takes_back_the_groups_it_added_when_a_later_one_fails_and_still_raises():
    workspace = [{"displayName": "a", "id": "g-1"}, {"displayName": "b", "id": "g-2"}]

    def add(group_id, member_id):
        if group_id == "g-2":
            raise httpx.ReadTimeout("slow")

    with (
        patch("service.access_control.service_principals.list_scim_resources", autospec=True, return_value=workspace),
        patch("service.access_control.service_principals.add_group_member", autospec=True, side_effect=add),
        patch("service.access_control.service_principals.remove_group_member", autospec=True) as remove,
        pytest.raises(httpx.ReadTimeout),
    ):
        service_principals.add_to_groups(SP, ["a", "b"])

    remove.assert_called_once_with("g-1", "sp-1")


def test_add_to_groups_names_the_groups_it_could_not_take_back_when_the_rollback_fails_too():
    workspace = [{"displayName": "a", "id": "g-1"}, {"displayName": "b", "id": "g-2"}]

    def add(group_id, member_id):
        if group_id == "g-2":
            raise httpx.ReadTimeout("slow")

    with (
        patch("service.access_control.service_principals.list_scim_resources", autospec=True, return_value=workspace),
        patch("service.access_control.service_principals.add_group_member", autospec=True, side_effect=add),
        patch("service.access_control.service_principals.remove_group_member", autospec=True, side_effect=httpx.ReadTimeout("slow")),
        pytest.raises(GroupRollbackError) as raised,
    ):
        service_principals.add_to_groups(SP, ["a", "b"])

    assert raised.value.groups == ["a"]
    assert isinstance(raised.value.__cause__, httpx.ReadTimeout)


def _grant_failing_at_the_second_group(remove_side_effect=None):
    workspace = [{"displayName": "a", "id": "g-1"}, {"displayName": "b", "id": "g-2"}]

    def add(group_id, member_id):
        if group_id == "g-2":
            raise httpx.ReadTimeout("the reply was lost")

    return (
        patch("service.access_control.service_principals.list_scim_resources", autospec=True, return_value=workspace),
        patch("service.access_control.service_principals.add_group_member", autospec=True, side_effect=add),
        patch("service.access_control.service_principals.remove_group_member", autospec=True, side_effect=remove_side_effect),
    )


def test_a_group_whose_add_was_applied_but_whose_reply_was_lost_is_taken_back_too(pointer):
    pointer.by_id.return_value = {**SP, "groups": [{"value": "g-1"}, {"value": "g-2"}]}
    listing, add, remove = _grant_failing_at_the_second_group()

    with listing, add, remove as gone, pytest.raises(httpx.ReadTimeout):
        service_principals.add_to_groups(SP, ["a", "b"])

    assert [c.args for c in gone.call_args_list] == [("g-1", "sp-1"), ("g-2", "sp-1")]


def test_a_group_that_cannot_be_shown_absent_is_rolled_back_and_named_when_that_fails_too(pointer):
    pointer.by_id.side_effect = httpx.ReadTimeout("slow")
    listing, add, remove = _grant_failing_at_the_second_group(remove_side_effect=httpx.ReadTimeout("slow"))

    with listing, add, remove, pytest.raises(GroupRollbackError) as raised:
        service_principals.add_to_groups(SP, ["a", "b"])

    assert raised.value.groups == ["a", "b"]
