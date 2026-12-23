from unittest.mock import MagicMock, patch

import httpx
import pytest

from tests.support.access_requests import REPO

from infra.clients import github
from shared.configs import Configs, GithubConfigs


def test_graphql_posts_the_query_to_the_graphql_endpoint_and_returns_the_body():
    response = MagicMock()
    response.json.return_value = {"data": {"r0": None}, "errors": [{"type": "NOT_FOUND"}]}

    with (
        patch("infra.clients.github.httpx.post", autospec=True, return_value=response) as post,
        patch("infra.clients.github._headers", autospec=True, return_value={"Authorization": "Bearer t"}),
    ):
        body = github.graphql("query { viewer { login } }")

    post.assert_called_once_with(GithubConfigs.GRAPHQL_API, headers={"Authorization": "Bearer t"}, json={"query": "query { viewer { login } }"}, timeout=30.0)
    assert body == {"data": {"r0": None}, "errors": [{"type": "NOT_FOUND"}]}


def test_graphql_raises_on_an_http_error():
    response = MagicMock()
    response.raise_for_status.side_effect = httpx.HTTPStatusError("401", request=MagicMock(), response=MagicMock(status_code=401))

    with (
        patch("infra.clients.github.httpx.post", autospec=True, return_value=response),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
        pytest.raises(httpx.HTTPStatusError),
    ):
        github.graphql("query { x }")


def test_get_file_uses_the_given_timeout_and_decodes_the_content():
    response = MagicMock()
    response.json.return_value = {"content": "aGVsbG8=", "sha": "abc"}

    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=response) as get,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        content, sha = github.get_file(REPO, "a/b.yaml", "main", timeout=4.0)

    assert (content, sha) == ("hello", "abc")
    assert get.call_args.kwargs["timeout"] == 4.0


def test_get_pull_request_reports_state_and_whether_it_was_merged():
    response = MagicMock()
    response.json.return_value = {"state": "closed", "merged": True}

    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=response) as get,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        assert github.get_pull_request(REPO, 287) == ("closed", True)

    assert get.call_args.args[0].endswith("/pulls/287")


def test_close_pull_request_patches_the_state_and_never_merges():
    with (
        patch("infra.clients.github.httpx.patch", autospec=True) as patch_request,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        github.close_pull_request(REPO, 287)

    assert patch_request.call_args.args[0].endswith("/pulls/287")
    assert patch_request.call_args.kwargs["json"] == {"state": "closed"}


def test_the_client_has_no_way_to_merge_a_pull_request():
    assert not [name for name in dir(github) if "merge" in name.lower() and callable(getattr(github, name))]


@pytest.mark.parametrize(("status", "expected"), [(200, True), (404, False)])
def test_branch_exists_looks_the_branch_up(status, expected):
    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=MagicMock(status_code=status)) as lookup,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        assert github.branch_exists(REPO, "govern/CENG-1") is expected

    assert lookup.call_args.args[0].endswith("/git/ref/heads/govern/CENG-1")


def test_branch_exists_raises_on_another_error():
    response = MagicMock(status_code=403)
    response.raise_for_status.side_effect = httpx.HTTPStatusError("403", request=MagicMock(), response=response)

    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=response),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
        pytest.raises(httpx.HTTPStatusError),
    ):
        github.branch_exists(REPO, "govern/CENG-1")


def test_commits_ahead_compares_the_base_with_the_head_and_returns_how_many_commits_the_head_has_more():
    response = MagicMock(status_code=200)
    response.json.return_value = {"ahead_by": 3, "behind_by": 5}
    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=response) as get,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        assert github.commits_ahead(REPO, "main", "govern/CENG-1") == 3

    assert get.call_args.args[0].endswith("/compare/main...govern/CENG-1")


def test_commits_ahead_raises_when_github_refuses():
    response = MagicMock(status_code=404)
    response.raise_for_status.side_effect = httpx.HTTPStatusError("404", request=MagicMock(), response=response)
    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=response),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
        pytest.raises(httpx.HTTPStatusError),
    ):
        github.commits_ahead(REPO, "main", "govern/CENG-1")


def _ref_response(sha="base-sha"):
    response = MagicMock(status_code=200)
    response.json.return_value = {"object": {"sha": sha}}
    return response


def test_fast_forward_branch_moves_the_branch_to_the_base_commit_without_force():
    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=_ref_response()) as get,
        patch("infra.clients.github.httpx.patch", autospec=True, return_value=MagicMock(status_code=200)) as patch_ref,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        assert github.fast_forward_branch(REPO, "govern/CENG-1") is True

    assert get.call_args.args[0].endswith(f"/git/ref/heads/{REPO.base_branch}")
    assert patch_ref.call_args.args[0].endswith("/git/refs/heads/govern/CENG-1")
    assert patch_ref.call_args.kwargs["json"] == {"sha": "base-sha", "force": False}


def test_fast_forward_branch_leaves_a_branch_that_github_refuses_to_fast_forward():
    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=_ref_response()),
        patch("infra.clients.github.httpx.patch", autospec=True, return_value=MagicMock(status_code=422)),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        assert github.fast_forward_branch(REPO, "govern/CENG-1") is False


def test_fast_forward_branch_raises_on_another_error():
    response = MagicMock(status_code=403)
    response.raise_for_status.side_effect = httpx.HTTPStatusError("403", request=MagicMock(), response=response)
    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=_ref_response()),
        patch("infra.clients.github.httpx.patch", autospec=True, return_value=response),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
        pytest.raises(httpx.HTTPStatusError),
    ):
        github.fast_forward_branch(REPO, "govern/CENG-1")


def test_update_file_writes_against_the_sha_the_caller_read_and_does_not_look_the_file_up():
    with (
        patch("infra.clients.github.httpx.put", autospec=True) as put,
        patch("infra.clients.github.try_get_file", autospec=True) as lookup,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        github.update_file(REPO, "rules.yaml", "govern/CENG-1", "new", "msg", expected_sha="blob-1")

    lookup.assert_not_called()
    assert put.call_args.kwargs["json"]["sha"] == "blob-1"


def test_update_file_without_an_expected_sha_uses_the_current_one():
    with (
        patch("infra.clients.github.httpx.put", autospec=True) as put,
        patch("infra.clients.github.try_get_file", autospec=True, return_value=("old", "blob-now")),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        github.update_file(REPO, "rules.yaml", "govern/CENG-1", "new", "msg")

    assert put.call_args.kwargs["json"]["sha"] == "blob-now"


def test_update_file_lets_a_conflict_with_a_newer_version_propagate():
    refused = MagicMock(status_code=409)
    refused.raise_for_status.side_effect = httpx.HTTPStatusError("409", request=MagicMock(), response=refused)

    with (
        patch("infra.clients.github.httpx.put", autospec=True, return_value=refused),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
        pytest.raises(httpx.HTTPStatusError),
    ):
        github.update_file(REPO, "rules.yaml", "govern/CENG-1", "new", "msg", expected_sha="stale")


@pytest.mark.parametrize(("body", "expected"), [({"merge_commit_sha": "abc123"}, "abc123"), ({"merge_commit_sha": None}, None), ({}, None)])
def test_result_commit_sha_reads_the_commit_a_merged_pull_request_produced(body, expected):
    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=MagicMock(json=MagicMock(return_value=body))) as get,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        assert github.result_commit_sha(REPO, 287) == expected

    assert get.call_args.args[0].endswith("/pulls/287")


def test_find_open_pull_request_returns_the_base_branch_it_targets():
    prs = [{"html_url": "https://github.com/o/r/pull/3", "number": 3, "base": {"ref": "main"}}]
    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=MagicMock(json=MagicMock(return_value=prs))),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        assert github.find_open_pull_request(REPO, "govern/CENG-1") == ("https://github.com/o/r/pull/3", 3, "main")


def test_find_open_pull_request_is_none_without_one():
    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=MagicMock(json=MagicMock(return_value=[]))),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        assert github.find_open_pull_request(REPO, "govern/CENG-1") is None


def test_find_landed_pull_request_skips_closed_unmerged_ones_and_other_bases():
    prs = [
        {"html_url": "https://github.com/o/r/pull/5", "number": 5, "merged_at": None, "base": {"ref": REPO.base_branch}},
        {"html_url": "https://github.com/o/r/pull/4", "number": 4, "merged_at": "2026-01-01T00:00:00Z", "base": {"ref": "other"}},
        {"html_url": "https://github.com/o/r/pull/3", "number": 3, "merged_at": "2026-01-01T00:00:00Z", "base": {"ref": REPO.base_branch}},
    ]
    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=MagicMock(json=MagicMock(return_value=prs))) as get,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        assert github.find_landed_pull_request(REPO, "govern/CENG-1") == ("https://github.com/o/r/pull/3", 3)

    assert get.call_args.kwargs["params"]["state"] == "closed"
    assert get.call_args.kwargs["params"]["head"].endswith(":govern/CENG-1")


def test_find_landed_pull_request_is_none_without_a_merged_one():
    prs = [{"html_url": "https://github.com/o/r/pull/5", "number": 5, "merged_at": None, "base": {"ref": REPO.base_branch}}]
    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=MagicMock(json=MagicMock(return_value=prs))),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        assert github.find_landed_pull_request(REPO, "govern/CENG-1") is None


def test_delete_branch_accepts_a_branch_that_is_already_gone():
    with (
        patch("infra.clients.github.httpx.delete", autospec=True, return_value=MagicMock(status_code=404)) as delete,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        github.delete_branch(REPO, "govern/CENG-1")

    assert delete.call_args.args[0].endswith("/git/refs/heads/govern/CENG-1")


def test_delete_branch_accepts_a_422_only_after_finding_the_branch_missing():
    with (
        patch("infra.clients.github.httpx.delete", autospec=True, return_value=MagicMock(status_code=422)),
        patch("infra.clients.github.httpx.get", autospec=True, return_value=MagicMock(status_code=404)) as lookup,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        github.delete_branch(REPO, "govern/CENG-1")

    assert lookup.call_args.args[0].endswith("/git/ref/heads/govern/CENG-1")


def test_delete_branch_raises_on_a_422_when_the_branch_still_exists():
    refused = MagicMock(status_code=422)
    refused.raise_for_status.side_effect = httpx.HTTPStatusError("422", request=MagicMock(), response=refused)

    with (
        patch("infra.clients.github.httpx.delete", autospec=True, return_value=refused),
        patch("infra.clients.github.httpx.get", autospec=True, return_value=MagicMock(status_code=200)),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
        pytest.raises(httpx.HTTPStatusError),
    ):
        github.delete_branch(REPO, "govern/CENG-1")


def test_delete_branch_raises_on_another_error():
    response = MagicMock(status_code=403)
    response.raise_for_status.side_effect = httpx.HTTPStatusError("403", request=MagicMock(), response=response)

    with (
        patch("infra.clients.github.httpx.delete", autospec=True, return_value=response),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
        pytest.raises(httpx.HTTPStatusError),
    ):
        github.delete_branch(REPO, "govern/CENG-1")


def test_every_call_goes_to_the_repository_named_by_the_settings_under_the_configured_owner():
    response = MagicMock()
    response.json.return_value = {"content": "aGk=", "sha": "s"}

    with (
        patch("infra.clients.github.httpx.get", autospec=True, return_value=response) as get,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        github.get_file(REPO, "configs/rules.yaml", "trunk")

    assert get.call_args.args[0] == f"https://api.github.com/repos/{GithubConfigs.OWNER}/data-platform/contents/configs/rules.yaml"
    assert get.call_args.kwargs["params"] == {"ref": "trunk"}


def test_a_new_branch_starts_from_the_base_branch_of_the_settings_and_a_pull_request_targets_it():
    found = MagicMock(status_code=404)
    base = MagicMock()
    base.json.return_value = {"object": {"sha": "abc"}}
    created = MagicMock()
    created.json.return_value = {"html_url": "https://github.com/o/r/pull/1"}

    with (
        patch("infra.clients.github.httpx.get", autospec=True, side_effect=[found, base]) as get,
        patch("infra.clients.github.httpx.post", autospec=True, side_effect=[MagicMock(), created]) as post,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        github.ensure_branch(REPO, "govern/CENG-1")
        github.create_pull_request(REPO, "title", "govern/CENG-1", "body")

    assert get.call_args_list[1].args[0].endswith("/data-platform/git/ref/heads/trunk")
    assert post.call_args_list[0].kwargs["json"] == {"ref": "refs/heads/govern/CENG-1", "sha": "abc"}
    assert post.call_args_list[1].kwargs["json"]["base"] == "trunk"


@pytest.fixture(name="app_auth")
def app_auth_fixture(monkeypatch):
    """GitHub App auth with no installation id configured, and a fresh token cache; yields the (get, post) mocks."""
    monkeypatch.setattr(Configs, "GITHUB_APP_ID", "1")
    monkeypatch.setattr(Configs, "GITHUB_APP_PRIVATE_KEY", "key")
    monkeypatch.setattr(Configs, "GITHUB_APP_INSTALLATION_ID", None)
    monkeypatch.setattr(github, "_installation_token", None)
    lookup = MagicMock()
    lookup.json.return_value = {"id": 99}
    minted = MagicMock()
    minted.json.return_value = {"token": "tok", "expires_at": "2099-01-01T00:00:00Z"}
    with (
        patch("infra.clients.github._app_jwt", autospec=True, return_value="jwt"),
        patch("infra.clients.github.httpx.get", autospec=True, return_value=lookup) as get,
        patch("infra.clients.github.httpx.post", autospec=True, return_value=minted) as post,
    ):
        yield get, post


def test_a_call_for_the_repository_finds_the_app_installation_of_that_repository(app_auth):
    get, post = app_auth

    headers = github._headers(REPO)

    assert get.call_args.args[0] == f"https://api.github.com/repos/{GithubConfigs.OWNER}/data-platform/installation"
    assert post.call_args.args[0] == "https://api.github.com/app/installations/99/access_tokens"
    assert headers["Authorization"] == "Bearer tok"


def test_a_call_that_names_no_repository_finds_the_installation_of_the_owner(app_auth):
    get, _ = app_auth

    github._headers()

    assert get.call_args.args[0] == f"https://api.github.com/orgs/{GithubConfigs.OWNER}/installation"


def test_try_get_file_is_none_for_a_missing_file_or_branch():
    error = httpx.HTTPStatusError("missing", request=MagicMock(), response=MagicMock(status_code=404))

    with patch("infra.clients.github.get_file", autospec=True, side_effect=error):
        assert github.try_get_file(REPO, "a.yaml", "govern/CENG-1") is None


def test_try_get_file_raises_on_any_other_error():
    error = httpx.HTTPStatusError("boom", request=MagicMock(), response=MagicMock(status_code=500))

    with patch("infra.clients.github.get_file", autospec=True, side_effect=error), pytest.raises(httpx.HTTPStatusError):
        github.try_get_file(REPO, "a.yaml", "main")


def test_delete_file_deletes_the_version_it_found_on_the_branch():
    with (
        patch("infra.clients.github.httpx.request", autospec=True) as request,
        patch("infra.clients.github.try_get_file", autospec=True, return_value=("old", "blob-now")),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        github.delete_file(REPO, "principals.yaml", "govern/CENG-1", "msg")

    assert request.call_args.args[0] == "DELETE"
    assert request.call_args.args[1].endswith("/contents/principals.yaml")
    assert request.call_args.kwargs["json"] == {"message": "msg", "sha": "blob-now", "branch": "govern/CENG-1"}


def test_delete_file_does_nothing_for_a_file_that_is_not_there():
    with (
        patch("infra.clients.github.httpx.request", autospec=True) as request,
        patch("infra.clients.github.try_get_file", autospec=True, return_value=None),
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        github.delete_file(REPO, "principals.yaml", "govern/CENG-1", "msg")

    request.assert_not_called()


def test_delete_file_deletes_the_version_the_caller_names_without_looking_the_file_up():
    with (
        patch("infra.clients.github.httpx.request", autospec=True) as request,
        patch("infra.clients.github.try_get_file", autospec=True) as lookup,
        patch("infra.clients.github._headers", autospec=True, return_value={}),
    ):
        github.delete_file(REPO, "principals.yaml", "govern/CENG-1", "msg", expected_sha="blob-1")

    lookup.assert_not_called()
    assert request.call_args.kwargs["json"]["sha"] == "blob-1"
