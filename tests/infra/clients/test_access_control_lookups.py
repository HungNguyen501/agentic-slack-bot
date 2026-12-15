import threading
import time
from unittest.mock import MagicMock, patch

import httpx
import psycopg
import pytest
from tests.support.access_requests import REPO

from domain.access_control.errors import CheckUnavailableError
from domain.skills.models import AgentSkill
from domain.dataset_sync.errors import DatasetNotSyncedError
from infra.clients import access_control_lookups


def test_base_rules_text_reads_the_rules_file_of_the_base_branch_with_the_given_timeout():
    with patch("infra.clients.access_control_lookups.github.get_file", autospec=True, return_value=("rules text", "sha")) as get_file:
        text = access_control_lookups.base_rules_text(REPO, 12.0)

    get_file.assert_called_once_with(REPO, REPO.rules_path, REPO.base_branch, timeout=12.0)
    assert text == "rules text"


@pytest.mark.parametrize("error", [httpx.ReadTimeout("slow"), httpx.ConnectError("down")])
def test_base_rules_text_turns_a_github_failure_into_check_unavailable(error):
    with (
        patch("infra.clients.access_control_lookups.github.get_file", autospec=True, side_effect=error),
        pytest.raises(CheckUnavailableError, match="GitHub"),
    ):
        access_control_lookups.base_rules_text(REPO, 5.0)


def test_workspace_group_names_lists_the_groups_display_names():
    groups = [{"displayName": "gpt-users"}, {"displayName": "other"}]

    with patch("infra.clients.access_control_lookups.list_scim_resources", autospec=True, return_value=groups) as listing:
        names = access_control_lookups.workspace_group_names(7.0)

    listing.assert_called_once_with("Groups", timeout=7.0, total_timeout=7.0)
    assert names == {"gpt-users", "other"}


def test_workspace_group_names_turns_a_databricks_failure_into_check_unavailable():
    with (
        patch("infra.clients.access_control_lookups.list_scim_resources", autospec=True, side_effect=httpx.ReadTimeout("slow")),
        pytest.raises(CheckUnavailableError, match="Databricks"),
    ):
        access_control_lookups.workspace_group_names(7.0)


def test_base_rules_text_stops_waiting_when_the_whole_call_passes_the_deadline():
    release = threading.Event()

    def slow_get_file(*args, **kwargs):
        release.wait(5)
        return "late", "sha"

    started = time.monotonic()
    try:
        with (
            patch("infra.clients.access_control_lookups.github.get_file", autospec=True, side_effect=slow_get_file),
            pytest.raises(CheckUnavailableError, match="GitHub: no answer within 0.1 s"),
        ):
            access_control_lookups.base_rules_text(REPO, 0.1)
    finally:
        release.set()

    assert time.monotonic() - started < 2


def test_workspace_group_names_stops_waiting_when_the_whole_call_passes_the_deadline():
    release = threading.Event()

    def slow_listing(*args, **kwargs):
        release.wait(5)
        return []

    started = time.monotonic()
    try:
        with (
            patch("infra.clients.access_control_lookups.list_scim_resources", autospec=True, side_effect=slow_listing),
            pytest.raises(CheckUnavailableError, match="Databricks: no answer within 0.1 s"),
        ):
            access_control_lookups.workspace_group_names(0.1)
    finally:
        release.set()

    assert time.monotonic() - started < 2


@pytest.mark.parametrize("error", [ValueError("not json"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), KeyError("content")])
def test_base_rules_text_turns_an_answer_that_cannot_be_read_into_check_unavailable(error):
    with (
        patch("infra.clients.access_control_lookups.github.get_file", autospec=True, side_effect=error),
        pytest.raises(CheckUnavailableError, match="GitHub"),
    ):
        access_control_lookups.base_rules_text(REPO, 5.0)


def test_workspace_group_names_turns_an_answer_that_is_not_json_into_check_unavailable():
    with (
        patch("infra.clients.access_control_lookups.list_scim_resources", autospec=True, side_effect=ValueError("Expecting value")),
        pytest.raises(CheckUnavailableError, match="Databricks"),
    ):
        access_control_lookups.workspace_group_names(7.0)


@pytest.mark.parametrize("body", [{"Resources": None}, [], None], ids=["null-resources", "body-is-a-list", "body-is-null"])
def test_workspace_group_names_turns_a_listing_of_the_wrong_shape_into_check_unavailable(body):
    response = MagicMock(spec=httpx.Response)
    response.json.return_value = body
    with (
        patch("infra.clients.databricks.scim.httpx.get", autospec=True, return_value=response),
        pytest.raises(CheckUnavailableError, match="Databricks"),
    ):
        access_control_lookups.workspace_group_names(7.0)


def test_workspace_group_names_turns_a_null_entry_of_the_listing_into_check_unavailable():
    with (
        patch("infra.clients.access_control_lookups.list_scim_resources", autospec=True, return_value=[None]),
        pytest.raises(CheckUnavailableError, match="Databricks"),
    ):
        access_control_lookups.workspace_group_names(7.0)


def test_form_reference_rows_reads_the_locations_and_the_tags_datasets():
    with patch("infra.clients.access_control_lookups.SupabaseDatasetRepository", autospec=True) as repo:
        repo.return_value.get_rows.side_effect = lambda dataset: [{"dataset": dataset}]

        locations, tags = access_control_lookups.form_reference_rows(5.0)

    assert (locations, tags) == ([{"dataset": "store_locations"}], [{"dataset": "row_filter_tags"}])


@pytest.mark.parametrize("error", [DatasetNotSyncedError("never synced"), psycopg.OperationalError("down")])
def test_form_reference_rows_turns_a_missing_snapshot_or_a_database_failure_into_check_unavailable(error):
    with patch("infra.clients.access_control_lookups.SupabaseDatasetRepository", autospec=True) as repo:
        repo.return_value.get_rows.side_effect = error

        with pytest.raises(CheckUnavailableError, match="Supabase"):
            access_control_lookups.form_reference_rows(5.0)


def test_skill_body_reads_the_skill_by_name():
    skill = AgentSkill(name="access-request-review", filename="19_x.md", body="text")
    with patch("infra.clients.access_control_lookups.agent_skills.get_by_name", autospec=True, return_value=skill) as get:
        assert access_control_lookups.skill_body("access-request-review", 5.0) == "text"

    get.assert_called_once_with("access-request-review")


def test_skill_body_is_unavailable_when_the_skill_is_not_in_the_table():
    with (
        patch("infra.clients.access_control_lookups.agent_skills.get_by_name", autospec=True, return_value=None),
        pytest.raises(CheckUnavailableError, match="not in the agent_skills table"),
    ):
        access_control_lookups.skill_body("access-request-review", 5.0)


def test_skill_body_is_unavailable_when_the_database_fails():
    with (
        patch("infra.clients.access_control_lookups.agent_skills.get_by_name", autospec=True, side_effect=psycopg.OperationalError("down")),
        pytest.raises(CheckUnavailableError, match="Supabase"),
    ):
        access_control_lookups.skill_body("access-request-review", 5.0)
