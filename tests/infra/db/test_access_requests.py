from functools import partial
from uuid import UUID

import pytest
from tests.support.access_requests import access_request
from tests.support.db import fake_connect as shared_fake_connect

from domain.access_control.errors import DecisionBusyError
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


def test_list_approved_for_principal_finds_the_requests_of_the_email_and_those_that_recorded_the_principal_whatever_their_email():
    with fake_connect(fetchall=[row(id=UUID("22222222-2222-4222-8222-222222222222"))]) as cur:
        found = access_requests.list_approved_for_principal("Jane@Example.com", "11111111-1111-4111-8111-111111111111", "sp-1")

    sql, params = cur.execute.call_args.args
    assert "(lower(user_email) = ANY(%s) OR service_principal_id = %s)" in sql
    assert "status = 'approved'" in sql
    assert "id <> %s" in sql
    assert "bot_id =" not in sql
    assert "SELECT *" not in sql
    assert params == (["svc-jane@example.com", "jane@example.com"], "sp-1", "11111111-1111-4111-8111-111111111111")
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


def test_replace_ticket_pr_urls_repoints_only_the_approved_requests_that_name_one_of_the_given_urls():
    with fake_connect() as cur:
        access_requests.replace_ticket_pr_urls("CENG-1", ["https://github.com/o/r/pull/3"], "https://github.com/o/r/pull/9")

    sql, params = cur.execute.call_args.args
    assert "SET pr_url = %s" in sql
    assert "ticket_id = %s" in sql
    assert "status = 'approved'" in sql
    assert "pr_url = ANY(%s)" in sql
    assert params == ("https://github.com/o/r/pull/9", "CENG-1", ["https://github.com/o/r/pull/3"])


def test_other_request_provisioned_looks_at_requests_that_made_this_very_principal_whatever_their_email_or_status():
    with fake_connect(fetchone={"provisioned": True}) as cur:
        assert access_requests.other_request_provisioned("11111111-1111-4111-8111-111111111111", "sp-1") is True

    sql, params = cur.execute.call_args.args
    assert "user_email" not in sql
    assert "service_principal_provisioned" in sql
    assert "service_principal_id = %s" in sql
    assert "status" not in sql
    assert "id <> %s" in sql
    assert params == ("11111111-1111-4111-8111-111111111111", "sp-1")


def test_update_access_request_status_stores_the_repository_settings_the_approval_used():
    settings = {"name": "data-platform", "base_branch": "trunk", "rules_path": "a.yaml", "service_principals_path": "b.yaml"}
    with fake_connect() as cur:
        access_requests.update_access_request_status("r1", "approved", pr_url="https://github.com/o/r/pull/9", repo_settings=settings)

    sql, params = cur.execute.call_args.args
    assert "repo_settings = COALESCE(%s, repo_settings)" in sql
    assert params[5].obj == settings
    assert params[-1] == "r1"


def test_update_access_request_status_leaves_the_stored_settings_alone_without_new_ones():
    with fake_connect() as cur:
        access_requests.update_access_request_status("r1", "rejected")

    assert cur.execute.call_args.args[1][5] is None


def test_clear_provisioned_forgets_that_the_request_made_its_principal():
    with fake_connect() as cur:
        access_requests.clear_provisioned("r1")

    sql, params = cur.execute.call_args.args
    assert "service_principal_provisioned = false WHERE id = %s" in sql
    assert params == ("r1",)


def test_record_principal_id_sets_the_id_of_that_request():
    with fake_connect() as cur:
        access_requests.record_principal_id("r1", "sp-1")

    sql, params = cur.execute.call_args.args
    assert "SET service_principal_id = %s WHERE id = %s" in sql
    assert params == ("sp-1", "r1")


def test_decision_lock_takes_a_lock_per_ticket_and_per_principal_name_and_holds_them_for_the_block():
    with fake_connect(fetchone={"locked": True}) as cur, access_requests.decision_lock("CENG-1", "Jane@Example.com"):
        assert cur.execute.call_count == 3

    keys = [call.args[1] for call in cur.execute.call_args_list]
    assert keys == [("access_ticket:CENG-1",), ("access_principal:jane@example.com",), ("access_principal:svc-jane@example.com",)]
    assert all("pg_try_advisory_xact_lock" in call.args[0] for call in cur.execute.call_args_list)


@pytest.mark.parametrize(
    ("answers", "busy"),
    [([False], "access_ticket:CENG-1"), ([True, False], "access_principal:jane@example.com"), ([True, True, False], "access_principal:svc-jane@example.com")],
)
def test_decision_lock_refuses_instead_of_waiting_when_any_lock_is_held(answers, busy):
    with fake_connect() as cur:
        cur.fetchone.side_effect = [{"locked": a} for a in answers]

        with pytest.raises(DecisionBusyError, match=busy), access_requests.decision_lock("CENG-1", "jane@example.com"):
            pytest.fail("the block must not run")


def lock_keys(email):
    with fake_connect(fetchone={"locked": True}) as cur, access_requests.decision_lock("CENG-1", email):
        pass
    return {call.args[1][0] for call in cur.execute.call_args_list[1:]}


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("jane@example.com", "svc-jane@example.com"),
        ("svc-jane@example.com", "svc-svc-jane@example.com"),
        ("jane@example.com", "JANE@example.com"),
    ],
    ids=["prefixed-and-bare", "legacy-doubled-name", "letter-case"],
)
def test_two_emails_that_can_name_one_service_principal_share_a_principal_lock(first, second):
    assert lock_keys(first) & lock_keys(second)


def test_emails_of_different_principals_share_no_principal_lock():
    assert not lock_keys("jane@example.com") & lock_keys("bob@example.com")


def test_a_request_that_recorded_no_principal_is_found_under_every_email_that_can_name_the_same_principal():
    with fake_connect(fetchall=[]) as cur:
        access_requests.list_approved_for_principal("svc-jane@example.com", "11111111-1111-4111-8111-111111111111", None)

    emails = cur.execute.call_args.args[1][0]
    assert {"jane@example.com", "svc-jane@example.com", "svc-svc-jane@example.com"} <= set(emails)
