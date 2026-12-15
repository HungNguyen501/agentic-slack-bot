"""Read-only lookups behind the advisory notes of a data access request summary: the base branch's rules file and the workspace's groups.

A failure becomes a `CheckUnavailableError`, so a note can say it could not check without the submission failing.
"""
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import httpx
import psycopg

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError
from domain.access_control.repo_settings import DataPlatformRepo
from domain.dataset_sync.errors import DatasetNotSyncedError
from infra.clients import github
from infra.clients.databricks import list_scim_resources
from infra.db import agent_skills
from infra.db.datasets import SupabaseDatasetRepository


def within[T](seconds: float, source: str, call: Callable[[], T]) -> T:
    """Run a lookup with a hard overall deadline (also used for the review model's call).

    An httpx timeout bounds one wait (one connect, one read), not the whole call: a GitHub App token request, its installation lookup and the
    file read each have their own, and a slow server can use all of them. The call runs on a thread so the caller stops waiting when the
    deadline passes; the thread is left to finish on its own (each of its waits is bounded, and the SCIM listing stops paging at its own
    deadline), and its result is dropped.

    Raises:
        CheckUnavailableError: The deadline passed, or the call failed with an HTTP error or an answer that could not be read.
    """
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(call).result(timeout=seconds)
    except TimeoutError as exc:
        raise CheckUnavailableError(f"{source}: no answer within {seconds:g} s") from exc
    except (httpx.HTTPError, psycopg.Error, DatasetNotSyncedError, ValueError, KeyError, TypeError, AttributeError) as exc:
        # ValueError covers a body that is not JSON, a content field that is not base64 and bytes that are not UTF-8; KeyError a reply
        # without the field the client reads; TypeError and AttributeError a field or entry of the wrong type (`Resources: null`, a null
        # in the list). The lookups only feed advisory notes, so none of them may fail the submission.
        raise CheckUnavailableError(f"{source}: {type(exc).__name__}") from exc
    finally:
        pool.shutdown(wait=False)


def base_rules_text(repo: DataPlatformRepo, timeout: float) -> str:
    """The text of rules_v2.yaml on the base branch.

    Raises:
        CheckUnavailableError: GitHub could not be read (error status, network failure, or no answer within `timeout` seconds in all).
    """
    content, _ = within(timeout, "GitHub", lambda: github.get_file(repo, repo.rules_path, repo.base_branch, timeout=timeout))
    return content


def skill_body(name: str, timeout: float) -> str:
    """The text of an agent skill that code reads (`data-platform-repo`, `access-request-review`).

    Raises:
        CheckUnavailableError: The skill is not in the table, or the database could not be read within `timeout` seconds.
    """
    skill = within(timeout, "Supabase", lambda: agent_skills.get_by_name(name))
    if skill is None:
        raise CheckUnavailableError(f"the {name} skill is not in the agent_skills table")
    return skill.body


def form_reference_rows(timeout: float) -> tuple[list[dict], list[dict]]:
    """The rows of the synced locations dataset and tags dataset the data access form is built from.

    Raises:
        CheckUnavailableError: A dataset was never synced, the database could not be read, or there was no answer within `timeout` seconds.
    """
    datasets = SupabaseDatasetRepository()
    return within(
        timeout, "Supabase", lambda: (datasets.get_rows(AccessControlConfigs.LOCATIONS_DATASET), datasets.get_rows(AccessControlConfigs.TAGS_DATASET))
    )


def workspace_group_names(timeout: float) -> set[str]:
    """The display names of the workspace's groups.

    Raises:
        CheckUnavailableError: Databricks could not be read (error status, network failure, or no answer within `timeout` seconds in all).
    """
    return within(
        timeout, "Databricks", lambda: {group.get("displayName") for group in list_scim_resources("Groups", timeout=timeout, total_timeout=timeout)}
    )
