from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from tests.support.access_requests import REPO


@pytest.fixture(name="world")
def world_fixture():
    """Every outside call of an approval, stubbed; the request is a pending service principal one."""
    names = {
        "category": "get_access_request_category",
        "authorized": "channel_authorized",
        "settings": "data_platform_repo.repo_settings",
        "find_or_create": "service_principals.find_or_create_service_principal",
        "add_to_groups": "service_principals.add_to_groups",
        "remove_from_groups": "service_principals.remove_from_groups",
        "store_credentials": "service_principal_credentials.store_credentials",
        "deactivate": "service_principals.deactivate_service_principal",
        "remember_inactive": "service_principals.remember_inactive",
        "approved_by_email": "list_approved_for_principal",
        "list_principals": "service_principals.list_service_principals",
        "base_emails": "data_platform_repo.base_rule_emails",
        "preflight_rules_problem": "data_platform_repo.rules_problem_before_principal",
        "resolved_problem": "data_platform_repo.rules_problem",
        "refresh_branch": "data_platform_repo.refresh_stale_branch",
        "open_pr": "data_platform_repo.open_data_access_pr",
        "published": "data_platform_repo.rule_in_open_pull_request",
        "merged_publication": "data_platform_repo.merged_publication",
        "approved_on_ticket": "list_approved_access_requests",
        "mark_provisioned": "mark_provisioned",
        "replace_urls": "replace_ticket_pr_urls",
        "record_principal": "record_principal_id",
        "clear_flag": "clear_provisioned",
        "closed_urls": "data_platform_repo.closed_pull_request_urls",
        "check_open_pr": "data_platform_repo.check_open_pull_request",
        "pr_merged": "data_platform_repo.request_pull_request_merged",
        "branch_exists": "data_platform_repo.ticket_branch_exists",
        "branch_lacks_rules": "data_platform_repo.ticket_branch_lacks_rules_file",
        "set_status": "update_access_request_status",
        "lock": "decision_lock",
        "get_request": "get_access_request",
    }
    with ExitStack() as stack:
        mocks = {key: stack.enter_context(patch(f"service.access_control.review.{target}", autospec=True)) for key, target in names.items()}
        w = SimpleNamespace(**mocks)
        w.authorized.return_value = True
        w.settings.return_value = REPO
        w.find_or_create.return_value = {"displayName": "svc-jane@example.com", "applicationId": "app-1", "id": "sp-1"}
        w.list_principals.return_value = []
        w.base_emails.return_value = set()
        w.preflight_rules_problem.return_value = False
        w.resolved_problem.return_value = None
        w.published.return_value = False
        w.merged_publication.return_value = None
        w.add_to_groups.return_value = {}
        w.remove_from_groups.return_value = []
        w.approved_on_ticket.return_value = []
        w.approved_by_email.return_value = []
        w.closed_urls.return_value = []
        w.pr_merged.return_value = False
        w.branch_exists.return_value = True
        w.branch_lacks_rules.return_value = False
        w.open_pr.return_value = "https://github.com/100xteam-ai/data-platform/pull/9"
        yield w
