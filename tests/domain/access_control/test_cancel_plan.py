import pytest

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.cancel_plan import describe_steps, plan_cancel, pull_request_in_repo, pull_request_number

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
        "keep_rule": False,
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
    assert "did not create or reactivate it for any request for this email" in result.principal_note


def test_a_principal_with_no_recorded_id_is_kept_and_the_plan_says_so():
    result = plan(principal_id=None)

    assert not result.deactivate_principal
    assert "no principal id is recorded" in result.principal_note


def test_a_request_without_a_service_principal_has_nothing_to_deactivate():
    result = plan(principal_type="Users", provisioned=True)

    assert (result.deactivate_principal, result.principal_note) == (False, "")


def test_steps_for_closing_name_the_pull_request_and_the_principal():
    steps = describe_steps(plan(), PR)

    assert steps[:2] == [AccessControlConfigs.CANCEL_RULE_REMOVE, f"close pull request {PR} (without merging) and delete its branch"]
    assert len(steps) == 3


def test_steps_for_a_shared_pull_request_say_it_is_refreshed():
    assert f"refresh the description of pull request {PR}" in describe_steps(plan(other_ids_on_ticket=["r2"]), PR)[1]


def test_steps_for_a_pull_request_closed_by_hand_take_the_rule_off_then_leave_it_and_clean_the_branch():
    steps = describe_steps(plan(pr_state="closed"), PR)

    assert steps[:2] == [AccessControlConfigs.CANCEL_RULE_REMOVE, f"leave pull request {PR} as it is (already closed, not merged) and delete its leftover branch"]


def test_steps_without_a_recorded_pull_request_change_nothing_on_github():
    assert describe_steps(plan(pr_url=None, pr_state="closed"), None)[0] == "change nothing on GitHub (no pull request is recorded for it)"


def test_the_rule_comes_off_an_open_pull_request_that_is_being_closed():
    assert plan().rule_action == "remove"


def test_the_rule_comes_off_a_retained_branch_even_when_its_pull_request_was_closed_by_hand():
    result = plan(pr_state="closed", other_ids_on_ticket=["r2"])

    assert result.rule_action == "remove"
    assert describe_steps(result, PR)[0] == AccessControlConfigs.CANCEL_RULE_REMOVE


def test_the_rule_comes_off_the_branch_of_a_closed_pull_request_before_the_branch_is_deleted():
    """A closed pull request can be reopened and merged while the cancel runs; its rule must not be on the branch then."""
    assert plan(pr_state="closed").rule_action == "remove"


def test_a_rule_that_is_still_needed_is_kept_and_the_plan_says_why():
    result = plan(keep_rule=True, other_ids_on_ticket=["r2"])

    assert result.rule_action == "keep"
    assert "also granted" in describe_steps(result, PR)[0]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/org/repo/pull/1", True),
        ("https://github.com/org/other/pull/1", False),
        ("https://github.com/elsewhere/repo/pull/1", False),
        (None, True),
        ("not a url", True),
    ],
)
def test_pull_request_in_repo_compares_the_owner_and_name_in_the_url(url, expected):
    assert pull_request_in_repo(url, "org", "repo") is expected


@pytest.mark.parametrize("others", [[], ["r2"]], ids=["last-on-ticket", "shared-ticket"])
def test_a_request_without_a_recorded_pull_request_has_no_github_work_at_all(others):
    result = plan(pr_url=None, pr_state="closed", other_ids_on_ticket=others)

    assert (result.close_pull_request, result.rule_action) == (False, "none")


@pytest.mark.parametrize("others", [[], ["r2"]], ids=["last-on-ticket", "shared-ticket"])
def test_a_merged_pull_request_that_does_not_hold_the_rule_has_no_github_work_but_the_principal_is_still_deactivated(others):
    result = plan(pr_state="merged", other_ids_on_ticket=others)

    assert (result.close_pull_request, result.rule_action, result.deactivate_principal) == (False, "none", True)
    assert "already merged" in describe_steps(result, PR)[0]
