from dataclasses import asdict
from datetime import UTC, datetime

from domain.access_control.repo_settings import DataPlatformRepo
from infra.db.access_requests import AccessRequest

REPO = DataPlatformRepo(
    name="data-platform",
    base_branch="trunk",
    rules_path="configs/rules.yaml",
    service_principals_path="configs/principals.yaml",
)


def access_request(**overrides) -> AccessRequest:
    """An approved service principal request with a pull request, as a reviewer would cancel it; override any field."""
    fields = {
        "id": "11111111-1111-4111-8111-111111111111",
        "bot_id": "data-nerd",
        "request_type": "table_row_filter_access",
        "channel": "C1",
        "thread_ts": "1.0",
        "reviewers": ["UREV"],
        "status": "approved",
        "ticket_id": "CENG-1689",
        "user_email": "jane@example.com",
        "principal_type": "Service principals",
        "display_name": "svc-jane@example.com",
        "principal": "app-1",
        "filter_column": "location_market",
        "allowed_value": "MN",
        "scope_column": "company_key",
        "scope_value": "example_com",
        "expires_at": datetime(2026, 12, 14, tzinfo=UTC),
        "created_at": datetime(2026, 12, 13, tzinfo=UTC),
        "updated_at": datetime(2026, 12, 13, tzinfo=UTC),
        "requester_id": "UASK",
        "groups": ["gpt-users"],
        "tags": ["cdp"],
        "service_principal_id": "sp-1",
        "pr_url": "https://github.com/100xteam-ai/data-platform/pull/287",
        "service_principal_provisioned": True,
        "repo_settings": asdict(REPO),
    }
    return AccessRequest(**{**fields, **overrides})
