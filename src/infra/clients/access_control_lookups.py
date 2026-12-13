"""Read-only lookups behind the advisory notes of a data access request summary: the base branch's rules file and the workspace's groups.

A failure becomes a `CheckUnavailableError`, so a note can say it could not check without the submission failing.
"""
import httpx

from domain.access_control.errors import CheckUnavailableError
from domain.access_control.repo_settings import DataPlatformRepo
from infra.clients import github
from infra.clients.databricks import list_scim_resources


def base_rules_text(repo: DataPlatformRepo, timeout: float) -> str:
    """The text of rules_v2.yaml on the base branch.

    Raises:
        CheckUnavailableError: GitHub could not be read (error status, network failure or timeout).
    """
    try:
        content, _ = github.get_file(repo, repo.rules_path, repo.base_branch, timeout=timeout)
    except httpx.HTTPError as exc:
        raise CheckUnavailableError(f"GitHub: {exc}") from exc
    return content


def workspace_group_names(timeout: float) -> set[str]:
    """The display names of the workspace's groups.

    Raises:
        CheckUnavailableError: Databricks could not be read (error status, network failure or timeout).
    """
    try:
        return {group.get("displayName") for group in list_scim_resources("Groups", timeout=timeout, total_timeout=timeout)}
    except httpx.HTTPError as exc:
        raise CheckUnavailableError(f"Databricks: {exc}") from exc
