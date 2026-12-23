from tests.support.access_requests import access_request

from service.access_control.verified import to_verified, verified_of


def test_a_stored_request_is_verified_with_its_own_display_name_and_principal():
    row = access_request(display_name="svc-stored@example.com", principal="app-stored")

    assert verified_of(row) == to_verified(row, "svc-stored@example.com", "app-stored")
