"""GitHub REST API client for the data-platform repo — auth, file/branch/PR primitives, no business logic. The repository, base branch and
paths come from the caller (`DataPlatformRepo`), not from this module."""
import base64
import json
import time
from datetime import datetime

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from domain.access_control.repo_settings import DataPlatformRepo
from shared.configs import Configs, GithubConfigs

_installation_token: tuple[str, float] | None = None


def _api(repo: DataPlatformRepo) -> str:
    return f"{GithubConfigs.API_ROOT}/repos/{GithubConfigs.OWNER}/{repo.name}"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _app_jwt() -> str:
    """Sign a short-lived RS256 JWT identifying the GitHub App (used only to mint installation tokens)."""
    now = int(time.time())
    # iat is backdated 60 s to tolerate clock drift, per GitHub's docs.
    claims = {"iat": now - 60, "exp": now + 9 * 60, "iss": Configs.GITHUB_APP_ID}
    signing_input = f"{_b64url(json.dumps({'alg': 'RS256', 'typ': 'JWT'}).encode())}.{_b64url(json.dumps(claims).encode())}"
    key = serialization.load_pem_private_key(Configs.GITHUB_APP_PRIVATE_KEY.replace("\\n", "\n").encode("utf-8"), password=None)
    signature = key.sign(signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input}.{_b64url(signature)}"


def _app_installation_token(repo: DataPlatformRepo | None) -> str:
    """Return a cached GitHub App installation access token, minting a new one shortly before expiry.

    Args:
        repo: The repository the call is for, whose installation is looked up when none is configured; None for a call that names no
            repository (GraphQL), which asks for the owner's installation instead.
    """
    global _installation_token
    if _installation_token and _installation_token[1] - time.time() > GithubConfigs.TOKEN_REFRESH_MARGIN_SECONDS:
        return _installation_token[0]

    app_headers = {"Authorization": f"Bearer {_app_jwt()}", "Accept": "application/vnd.github+json"}
    installation_id = Configs.GITHUB_APP_INSTALLATION_ID
    if not installation_id:
        lookup_url = f"{_api(repo)}/installation" if repo else f"{GithubConfigs.API_ROOT}/orgs/{GithubConfigs.OWNER}/installation"
        lookup = httpx.get(lookup_url, headers=app_headers, timeout=30.0)
        lookup.raise_for_status()
        installation_id = str(lookup.json()["id"])

    resp = httpx.post(f"{GithubConfigs.API_ROOT}/app/installations/{installation_id}/access_tokens", headers=app_headers, timeout=30.0)
    resp.raise_for_status()
    data = resp.json()
    expires_at = time.mktime(time.strptime(data["expires_at"], "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
    _installation_token = (data["token"], expires_at)
    return data["token"]


def _headers(repo: DataPlatformRepo | None = None) -> dict:
    if Configs.GITHUB_APP_ID and Configs.GITHUB_APP_PRIVATE_KEY:
        token = _app_installation_token(repo)
    else:
        token = Configs.GIT_REPO_PAT_DATA_PLATFORM
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}


def get_file(repo: DataPlatformRepo, path: str, ref: str, timeout: float = 30.0) -> tuple[str, str]:
    """Fetch a file's decoded content and blob sha at a given ref (branch, tag, or commit)."""
    resp = httpx.get(f"{_api(repo)}/contents/{path}", headers=_headers(repo), params={"ref": ref}, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    return base64.b64decode(data["content"]).decode("utf-8"), data["sha"]


def try_get_file(repo: DataPlatformRepo, path: str, ref: str) -> tuple[str, str] | None:
    """`get_file`, or None when the file (or the ref it is read at, such as a deleted branch) does not exist."""
    try:
        return get_file(repo, path, ref)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404:
            raise
        return None


def branch_exists(repo: DataPlatformRepo, branch: str) -> bool:
    """Whether the branch exists in the repository."""
    resp = httpx.get(f"{_api(repo)}/git/ref/heads/{branch}", headers=_headers(repo), timeout=30.0)
    if resp.status_code == 404:
        return False
    resp.raise_for_status()
    return True


def ensure_branch(repo: DataPlatformRepo, branch: str) -> None:
    """Create `branch` off the base branch's current commit if it doesn't already exist."""
    check = httpx.get(f"{_api(repo)}/git/ref/heads/{branch}", headers=_headers(repo), timeout=30.0)
    if check.status_code == 200:
        return

    base = httpx.get(f"{_api(repo)}/git/ref/heads/{repo.base_branch}", headers=_headers(repo), timeout=30.0)
    base.raise_for_status()
    base_sha = base.json()["object"]["sha"]

    resp = httpx.post(
        f"{_api(repo)}/git/refs",
        headers=_headers(repo),
        json={"ref": f"refs/heads/{branch}", "sha": base_sha},
        timeout=30.0,
    )
    resp.raise_for_status()


def commits_ahead(repo: DataPlatformRepo, base: str, head: str) -> int:
    """How many commits `head` has that `base` lacks (0 when `head` is the same as `base` or an ancestor of it): a pull request needs at least one."""
    resp = httpx.get(f"{_api(repo)}/compare/{base}...{head}", headers=_headers(repo), timeout=30.0)
    resp.raise_for_status()
    return int(resp.json()["ahead_by"])


def fast_forward_branch(repo: DataPlatformRepo, branch: str) -> bool:
    """Move `branch` to the base branch's current commit, only as a fast-forward: False when GitHub refuses because the branch has a commit the
    base lacks (someone pushed to it), in which case it is left as it is."""
    base = httpx.get(f"{_api(repo)}/git/ref/heads/{repo.base_branch}", headers=_headers(repo), timeout=30.0)
    base.raise_for_status()
    resp = httpx.patch(
        f"{_api(repo)}/git/refs/heads/{branch}",
        headers=_headers(repo),
        json={"sha": base.json()["object"]["sha"], "force": False},
        timeout=30.0,
    )
    if resp.status_code == 422:
        return False
    resp.raise_for_status()
    return True


def update_file(repo: DataPlatformRepo, path: str, branch: str, content: str, message: str, expected_sha: str | None = None) -> None:
    """Create or overwrite a file on `branch` with `content` (a single commit on that branch).

    Args:
        expected_sha: The blob sha of the version the content was made from. GitHub then refuses the write (409) when the file changed since,
            instead of overwriting the newer version; without it the file's current sha is looked up and used, which is only right for a
            caller that did not read the file first.
    """
    sha = expected_sha
    if sha is None:
        found = try_get_file(repo, path, branch)
        sha = found[1] if found else None

    payload = {
        "message": message,
        "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha

    resp = httpx.put(f"{_api(repo)}/contents/{path}", headers=_headers(repo), json=payload, timeout=30.0)
    resp.raise_for_status()


def delete_file(repo: DataPlatformRepo, path: str, branch: str, message: str, expected_sha: str | None = None) -> None:
    """Delete a file from `branch` (a single commit); a file that is not there is already deleted.

    Args:
        expected_sha: The blob sha of the version to delete. GitHub then refuses (409) when the file changed since, instead of deleting the newer
            version; without it the file's current sha is looked up and used.
    """
    sha = expected_sha
    if sha is None:
        found = try_get_file(repo, path, branch)
        if found is None:
            return
        sha = found[1]
    resp = httpx.request(
        "DELETE", f"{_api(repo)}/contents/{path}", headers=_headers(repo), json={"message": message, "sha": sha, "branch": branch}, timeout=30.0
    )
    resp.raise_for_status()


def find_open_pull_request(repo: DataPlatformRepo, branch: str) -> tuple[str, int, str] | None:
    """Return the (html_url, number, base branch) of an already-open PR for this branch, if one exists."""
    resp = httpx.get(
        f"{_api(repo)}/pulls",
        headers=_headers(repo),
        params={"head": f"{GithubConfigs.OWNER}:{branch}", "state": "open"},
        timeout=30.0,
    )
    resp.raise_for_status()
    prs = resp.json()
    return (prs[0]["html_url"], prs[0]["number"], prs[0]["base"]["ref"]) if prs else None


def find_landed_pull_request(repo: DataPlatformRepo, branch: str, created_after: datetime) -> tuple[str, int] | None:
    """Return the (html_url, number) of the most recently merged PR from this branch into the repo's base branch that was opened at or after
    `created_after`, if any (the branch itself may be gone: GitHub keeps the head reference of a closed PR; a ticket id can be reused, and a PR of
    an earlier use is no publication of a request made later)."""
    resp = httpx.get(
        f"{_api(repo)}/pulls",
        headers=_headers(repo),
        params={"head": f"{GithubConfigs.OWNER}:{branch}", "state": "closed", "sort": "updated", "direction": "desc", "per_page": 30},
        timeout=30.0,
    )
    resp.raise_for_status()
    for pr in resp.json():
        if pr.get("merged_at") and pr["base"]["ref"] == repo.base_branch and datetime.fromisoformat(pr["created_at"]) >= created_after:
            return pr["html_url"], pr["number"]
    return None


def create_pull_request(repo: DataPlatformRepo, title: str, head: str, body: str) -> str:
    """Open a PR from `head` into the base branch and return its html_url."""
    resp = httpx.post(
        f"{_api(repo)}/pulls",
        headers=_headers(repo),
        json={"title": title, "head": head, "base": repo.base_branch, "body": body},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()["html_url"]


def graphql(query: str) -> dict:
    """Run a GraphQL query and return the decoded response body.

    The body carries `data` and, when only part of the query could be resolved (e.g. a repo the credentials
    can't see), `errors` as well — callers decide what a null field means. An HTTP-level failure raises.
    """
    resp = httpx.post(GithubConfigs.GRAPHQL_API, headers=_headers(), json={"query": query}, timeout=30.0)
    resp.raise_for_status()
    return resp.json()


def update_pull_request(repo: DataPlatformRepo, number: int, title: str, body: str) -> None:
    """Overwrite an open PR's title and body."""
    resp = httpx.patch(f"{_api(repo)}/pulls/{number}", headers=_headers(repo), json={"title": title, "body": body}, timeout=30.0)
    resp.raise_for_status()


def get_pull_request(repo: DataPlatformRepo, number: int) -> tuple[str, bool]:
    """Return a pull request's (state, merged): state is "open" or "closed"; merged is True only for a merged one."""
    resp = httpx.get(f"{_api(repo)}/pulls/{number}", headers=_headers(repo), timeout=30.0)
    resp.raise_for_status()
    data = resp.json()
    return data["state"], bool(data.get("merged"))


def result_commit_sha(repo: DataPlatformRepo, number: int) -> str | None:
    """The commit a merged pull request produced on its base branch (GitHub records it as `merge_commit_sha`), None when it has none."""
    resp = httpx.get(f"{_api(repo)}/pulls/{number}", headers=_headers(repo), timeout=30.0)
    resp.raise_for_status()
    return resp.json().get("merge_commit_sha") or None


def close_pull_request(repo: DataPlatformRepo, number: int) -> None:
    """Close a pull request without merging it (closing an already closed one changes nothing)."""
    resp = httpx.patch(f"{_api(repo)}/pulls/{number}", headers=_headers(repo), json={"state": "closed"}, timeout=30.0)
    resp.raise_for_status()


def delete_branch(repo: DataPlatformRepo, branch: str) -> None:
    """Delete a branch; one that is already gone is not an error.

    GitHub answers 404 for a missing branch but 422 both for a missing reference and for a deletion it refuses, so a 422 counts as gone only
    after the branch is looked up and found missing.
    """
    resp = httpx.delete(f"{_api(repo)}/git/refs/heads/{branch}", headers=_headers(repo), timeout=30.0)
    if resp.status_code == 404:
        return
    if resp.status_code == 422:
        lookup = httpx.get(f"{_api(repo)}/git/ref/heads/{branch}", headers=_headers(repo), timeout=30.0)
        if lookup.status_code == 404:
            return
    resp.raise_for_status()
