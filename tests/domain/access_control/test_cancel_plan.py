import pytest

from domain.access_control.cancel_plan import describe_steps, plan_cancel, pull_request_number

PR = "https://github.com/org/repo/pull/287"


def plan(**overrides):
    args = {
        "principal_type": "Service principals",
        "principal_name": "svc-jane@example.com",
        "pr_url": PR,
        "pr_state": "open",
        "other_ids_on_ticket": [],
        "other_ids_same_email": [],
        "provisioned": True,
        "principal_id": "sp-1",
    }
    return plan_cancel(**{**args, **overrides})


def test_pull_request_number_is_read_from_the_url():
    assert pull_request_number(PR) == 287


@pytest.mark.parametrize("url", [None, "", "https://github.com/org/repo"])
def test_pull_request_number_is_none_without_a_pull_request_url(url):
    assert pull_request_number(url) is None


def test_the_only_request_on_a_ticket_closes_the_pull_request_and_deactivates_the_principal_it_made():
    result = plan()

    assert (result.close_pull_request, result.deactivate_principal, result.pr_number) == (True, True, 287)
    assert "deactivate service principal `svc-jane@example.com`" in result.principal_note


def test_another_approved_request_on_the_ticket_keeps_the_pull_request_open():
    assert plan(other_ids_on_ticket=["r2"]).close_pull_request is False


def test_another_approved_request_for_the_same_email_keeps_the_principal_active_and_names_it():
    result = plan(other_ids_same_email=["r2", "r3"])

    assert result.deactivate_principal is False
    assert "`r2`, `r3`" in result.principal_note


def test_a_principal_this_approval_did_not_provision_is_never_deactivated():
    result = plan(provisioned=False)

    assert result.deactivate_principal is False
    assert "did not create it" in result.principal_note


def test_a_principal_with_no_recorded_id_is_kept_and_the_plan_says_so():
    result = plan(principal_id=None)

    assert not result.deactivate_principal
    assert "no principal id is recorded" in result.principal_note


def test_a_request_without_a_service_principal_has_nothing_to_deactivate():
    result = plan(principal_type="Users", provisioned=True)

    assert (result.deactivate_principal, result.principal_note) == (False, "")


def test_steps_for_closing_name_the_pull_request_and_the_principal():
    steps = describe_steps(plan(), PR)

    assert steps[0] == f"remove its rule from {PR}, close that pull request (without merging) and delete its branch"
    assert len(steps) == 2


def test_steps_for_a_shared_pull_request_say_it_is_refreshed():
    assert "refresh the pull request's description" in describe_steps(plan(other_ids_on_ticket=["r2"]), PR)[0]


def test_steps_for_a_pull_request_closed_by_hand_say_to_leave_it_and_clean_the_branch():
    assert describe_steps(plan(pr_state="closed"), PR)[0] == f"leave the pull request {PR} as it is (already closed, not merged) and delete its leftover branch"


def test_steps_without_a_recorded_pull_request_change_nothing_on_github():
    assert describe_steps(plan(pr_url=None, pr_state="closed"), None)[0] == "change nothing on GitHub (no pull request is recorded for it)"
