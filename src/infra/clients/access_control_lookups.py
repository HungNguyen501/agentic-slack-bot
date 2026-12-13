"""Read-only lookups behind the advisory notes of a data access request summary: the base branch's rules file and the workspace's groups.

A failure becomes a `CheckUnavailableError`, so a note can say it could not check without the submission failing.
"""
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import httpx

from domain.access_control.errors import CheckUnavailableError
from domain.access_control.repo_settings import DataPlatformRepo
from infra.clients import github
from infra.clients.databricks import list_scim_resources


def _within[T](seconds: float, source: str, call: Callable[[], T]) -> T:
    """Run a lookup with a hard overall deadline.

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
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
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
    content, _ = _within(timeout, "GitHub", lambda: github.get_file(repo, repo.rules_path, repo.base_branch, timeout=timeout))
    return content


def workspace_group_names(timeout: float) -> set[str]:
    """The display names of the workspace's groups.

    Raises:
        CheckUnavailableError: Databricks could not be read (error status, network failure, or no answer within `timeout` seconds in all).
    """
    return _within(
        timeout, "Databricks", lambda: {group.get("displayName") for group in list_scim_resources("Groups", timeout=timeout, total_timeout=timeout)}
    )
