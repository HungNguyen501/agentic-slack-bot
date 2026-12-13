from functools import partial
from uuid import UUID

from tests.support.access_requests import access_request
from tests.support.db import fake_connect as shared_fake_connect

from infra.db import access_requests

fake_connect = partial(shared_fake_connect, "infra.db.access_requests.connect")


def row(**overrides):
    request = access_request()
    base = {k: getattr(request, k) for k in request.__dataclass_fields__}
    base["id"] = UUID(base["id"])
    return {**base, **overrides}


def test_a_row_maps_the_cancel_columns_and_defaults_them_for_old_rows():
    mapped = access_requests._row_to_access_request(row(service_principal_provisioned=None, cancelled_by=None))

    assert (mapped.service_principal_provisioned, mapped.cancelled_by, mapped.cancelled_at) == (False, None, None)


def test_a_cancelled_row_maps_who_and_when():
    mapped = access_requests._row_to_access_request(row(status="cancelled", cancelled_by="UREV", service_principal_provisioned=True))

    assert (mapped.status, mapped.cancelled_by, mapped.service_principal_provisioned) == ("cancelled", "UREV", True)


def test_list_approved_by_email_is_case_insensitive_workspace_wide_and_leaves_the_request_out():
    with fake_connect(fetchall=[row(id=UUID("22222222-2222-4222-8222-222222222222"))]) as cur:
        found = access_requests.list_approved_by_email("Jane@Example.com", "11111111-1111-4111-8111-111111111111")

    sql, params = cur.execute.call_args.args
    assert "lower(user_email) = lower(%s)" in sql
    assert "status = 'approved'" in sql
    assert "id <> %s" in sql
    assert "bot_id =" not in sql
    assert "SELECT *" not in sql
    assert params == ("Jane@Example.com", "11111111-1111-4111-8111-111111111111")
    assert [r.id for r in found] == ["22222222-2222-4222-8222-222222222222"]


def test_mark_provisioned_only_sets_the_flag():
    with fake_connect() as cur:
        access_requests.mark_provisioned("r1")

    sql, params = cur.execute.call_args.args
    assert "service_principal_provisioned = true" in sql
    assert params == ("r1",)


def test_cancel_access_request_only_changes_an_approved_request_and_reports_whether_it_did():
    with fake_connect(rowcount=1) as cur:
        assert access_requests.cancel_access_request("r1", "UREV") is True

    sql, params = cur.execute.call_args.args
    assert "status = 'cancelled'" in sql
    assert "WHERE id = %s AND status = 'approved'" in sql
    assert params == ("UREV", "r1")


def test_cancel_access_request_is_false_when_another_cancel_got_there_first():
    with fake_connect(rowcount=0):
        assert access_requests.cancel_access_request("r1", "UREV") is False
