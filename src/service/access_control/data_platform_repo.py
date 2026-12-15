"""Access-control edits to the data-platform repo: rules_v2.yaml / service_principals.yaml on a per-ticket branch and PR."""
import logging
import re

from domain.access_control.access_control_rules import has_rule_for_principal, has_unexplained_rule, holds_rule, remove_rules_entry, rule_emails
from domain.access_control.access_request_pr import PrEntry, build_pr
from domain.access_control.access_request_submission import VerifiedAccessRequest
from domain.access_control.cancel_plan import pull_request_in_repo, pull_request_number
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import PullRequestBaseError, RepoSettingsError, RuleNotRemovableError
from domain.access_control.repo_settings import DataPlatformRepo, parse_repo_settings
from infra.clients import github
from infra.db import agent_skills
from shared.configs import GithubConfigs

log = logging.getLogger("service.access_control.data_platform_repo")


def repo_settings() -> DataPlatformRepo:
    """The repository, base branch and files to use, read from the `data-platform-repo` skill (see `AccessControlConfigs.REPO_SETTINGS_SKILL`).

    Read once at the start of an operation and passed to every call below, so one approval or cancel never mixes two versions of the settings.

    Raises:
        RepoSettingsError: The skill is not in the table or its `config` block is not usable.
    """
    skill = agent_skills.get_by_name(AccessControlConfigs.REPO_SETTINGS_SKILL)
    if skill is None:
        raise RepoSettingsError(AccessControlConfigs.REPO_SETTINGS_NOT_FOUND)
    return parse_repo_settings(skill.body)


def repo_settings_or_refusal() -> DataPlatformRepo | str:
    """`repo_settings()`, or the reply that refuses a reviewer's approve or cancel when the settings can't be read (nothing has been changed yet)."""
    try:
        return repo_settings()
    except RepoSettingsError as exc:
        log.warning("Data platform repository settings unusable: %s", exc)
        return AccessControlConfigs.REPO_SETTINGS_UNAVAILABLE.format(reason=exc)


def pull_request_text(
    ticket_id: str, members: list[tuple[VerifiedAccessRequest, str | None]], existing_emails: set[str]
) -> tuple[str, str]:
    """The title and body of a ticket's pull request, covering every request on it.

    Args:
        ticket_id: The governance ticket id.
        members: Each request on the pull request and the Slack user who asked for it.
        existing_emails: The people who already have a rule on the base branch (`base_rule_emails`), so an earlier entry stays classified the
            same on each refresh.
    """
    return build_pr(ticket_id, [PrEntry(verified, requester_id, verified.user_email.lower() not in existing_emails) for verified, requester_id in members])


def _branch_name(ticket_id: str) -> str:
    """Build a git-ref-safe branch name from a free-text ticket id."""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", ticket_id.strip()).strip("-.") or "unspecified"
    return f"govern/{safe}"


def base_rule_emails(repo: DataPlatformRepo) -> set[str]:
    """Return every user_email (lower case) already present in the rules file on the base branch (i.e. existing users)."""
    content, _ = github.get_file(repo, repo.rules_path, repo.base_branch)
    return rule_emails(content)


def check_open_pull_request(repo: DataPlatformRepo, ticket_id: str) -> tuple[str, int] | None:
    """The (url, number) of the ticket's open pull request, None when there is none.

    Raises:
        PullRequestBaseError: It targets another base branch than the settings name now (the skill's `base_branch` changed while it was
            open): adding to it would put the change on a branch the settings no longer say is the base, and record the new settings for it.
    """
    existing = github.find_open_pull_request(repo, _branch_name(ticket_id))
    if existing is None:
        return None
    url, number, base = existing
    if base != repo.base_branch:
        raise PullRequestBaseError(url, base)
    return url, number


def other_open_pull_request(repo: DataPlatformRepo, ticket_id: str, pr_number: int) -> str | None:
    """The URL of an open pull request on the ticket's branch that is not number `pr_number`, None when there is none (or it is that one).

    The branch is shared by every pull request of the ticket: a request whose pull request was closed by hand and a later approval that opened
    another on the same branch (whose URL the earlier request may not have been repointed at) must not edit or delete the other's branch.
    """
    existing = github.find_open_pull_request(repo, _branch_name(ticket_id))
    return None if existing is None or existing[1] == pr_number else existing[0]


def ticket_branch_exists(repo: DataPlatformRepo, ticket_id: str) -> bool:
    """Whether the ticket's branch is in the repository (kept after a merge, or left by a pull request closed by hand)."""
    return github.branch_exists(repo, _branch_name(ticket_id))


def ticket_branch_lacks_rules_file(repo: DataPlatformRepo, ticket_id: str) -> bool:
    """Whether the ticket's branch exists without the rules file the settings name (a missing branch is fine: it is made from the base branch)."""
    branch = _branch_name(ticket_id)
    return github.try_get_file(repo, repo.rules_path, branch) is None and github.branch_exists(repo, branch)


def open_data_access_pr(
    repo: DataPlatformRepo,
    ticket_id: str,
    user_email: str,
    rules_entry_text: str,
    service_principals_yaml: str | None,
    pr_title: str,
    pr_body: str,
) -> str:
    """Append a row-filter rule (and optionally replace the SP audit snapshot) and open a PR.

    Multiple approved requests can share a ticket_id (hence the same branch/PR) — e.g. one
    ticket covering access for two different users — each lands as its own commit (tagged with
    its user_email) and the PR's title/body are refreshed to cover all of them. So the base content to append onto is
    always read from the *branch* (which already reflects any earlier requests' appends),
    never from `main`. A freshly created branch is itself an exact copy of main, so this is
    never missing the file. Retry-safety for re-approving the *same* request comes from
    checking whether its exact entry text is already present before appending again — RQ
    retrying this call, or a reviewer re-sending "approve", can't produce a duplicate line.
    Branch creation and PR creation are both check-then-create.

    Args:
        repo: The repository, base branch and files (`repo_settings()`).
        ticket_id: The governance ticket id — determines the branch name
            ("govern/<ticket_id>", sanitized for git ref safety).
        user_email: The user this call's commits are for; included in each commit message
            ("govern: <ticket_id> <content of changes> <user_email>") to identify the update.
        rules_entry_text: The new rules_v2.yaml entry, as a fully-formed text block to append.
        service_principals_yaml: Full replacement content for service_principals.yaml, or None
            to leave that file untouched (the "Users" principal_type path never touches it).
        pr_title: Pull request title.
        pr_body: Pull request body (already filled from the PR template, consolidated across
            every approved request on the ticket). Overwrites an already-open PR's body.

    Returns:
        The opened (or already-open) pull request's html_url.
    """
    branch = _branch_name(ticket_id)
    existing = check_open_pull_request(repo, ticket_id)
    github.ensure_branch(repo, branch)

    current_rules_content, rules_sha = github.get_file(repo, repo.rules_path, branch)
    if rules_entry_text not in current_rules_content:
        if not current_rules_content.endswith("\n"):
            current_rules_content += "\n"
        github.update_file(
            repo,
            repo.rules_path,
            branch,
            current_rules_content + rules_entry_text,
            f"govern: {ticket_id} Add/ update row filter access rule for {user_email}",
            expected_sha=rules_sha,
        )

    if service_principals_yaml is not None:
        github.update_file(
            repo,
            repo.service_principals_path,
            branch,
            service_principals_yaml,
            f"govern: {ticket_id} Update service principals audit snapshot for {user_email}",
        )

    if existing:
        url, number = existing
        github.update_pull_request(repo, number, pr_title, pr_body)
        return url

    return github.create_pull_request(repo, pr_title, branch, pr_body)


def pull_request_state(repo: DataPlatformRepo, pr_number: int) -> str:
    """The state of a pull request: "open", "closed" (not merged) or "merged"."""
    state, merged = github.get_pull_request(repo, pr_number)
    return "merged" if merged else state


def rule_on_base_branch(repo: DataPlatformRepo, rules_entry_text: str, user_email: str) -> bool:
    """Whether the base branch's rules file holds the rule of this entry, in the same or another formatting (an approval then appended nothing,
    so a cancel must not remove it, and a merged pull request that has it made it live)."""
    content, _ = github.get_file(repo, repo.rules_path, repo.base_branch)
    return holds_rule(content, rules_entry_text, user_email)


def rule_in_merged_pull_request(repo: DataPlatformRepo, pr_number: int, rules_entry_text: str, user_email: str) -> bool:
    """Whether what a merged pull request merged holds a rule for this entry's person and principal, read at the commit it produced (not on a
    branch that has moved on since: a rule edited after the merge was still live when it merged, and the skill's base branch may have changed).

    A rule edited before the merge (another access value or display name) still grants access, so it counts as held. True also when that
    can't be told (no merge commit recorded, or no rules file at it): a cancel must not mistake "unknown" for "absent".
    """
    sha = github.result_commit_sha(repo, pr_number)
    if sha is None:
        return True
    found = github.try_get_file(repo, repo.rules_path, sha)
    return True if found is None else has_rule_for_principal(found[0], rules_entry_text, user_email)


def closed_pull_request_urls(repo: DataPlatformRepo, pr_urls: set[str]) -> list[str]:
    """The pull requests among these, in this repository, that are closed without merging (not open, not merged, not unreadable)."""
    closed = []
    for url in sorted(pr_urls):
        number = pull_request_number(url)
        if number is not None and pull_request_in_repo(url, GithubConfigs.OWNER, repo.name) and pull_request_state(repo, number) == "closed":
            closed.append(url)
    return closed


def check_retained_rules(repo: DataPlatformRepo, ticket_id: str, user_email: str, other_entries: list[str]) -> None:
    """For a cancel that leaves the request's rule on the branch (it is shared, or the base branch has it): check that the branch holds nothing
    else for this person than the base branch and the other requests on the ticket account for, so an edited rule can't stay in the pull request
    behind a cancel that reports success.

    Raises:
        RuleNotRemovableError: See `remove_rule`.
    """
    branch = _branch_name(ticket_id)
    found = github.try_get_file(repo, repo.rules_path, branch)
    if found is None:
        _refuse_missing_rules_file(repo, branch)
        return
    base_content, _ = github.get_file(repo, repo.rules_path, repo.base_branch)
    if has_unexplained_rule(found[0], user_email, [base_content, *other_entries]):
        raise RuleNotRemovableError(f"{branch} holds a rule for {user_email} that was not appended by an approval of this ticket")


def _refuse_missing_rules_file(repo: DataPlatformRepo, branch: str) -> None:
    """A branch that is gone has nothing to check or remove. A branch that exists without the rules file the skill names now is not the one the
    approval wrote to (the skill's path changed), and treating that as "removed" would leave the rule in the open pull request."""
    if github.branch_exists(repo, branch):
        raise RuleNotRemovableError(f"{repo.rules_path} is not on {branch}: the rules path in the skill changed since the approval")


def request_pull_request_merged(settings: dict | None, pr_url: str | None) -> bool:
    """Whether the pull request a request recorded is merged, read under the settings that request was approved with (they may name another
    repository than the skill does now). False when it can't be told: no settings, no recorded pull request, or one in another repository."""
    number = pull_request_number(pr_url)
    if settings is None or number is None:
        return False
    try:
        approved_with = DataPlatformRepo(**settings)
    except TypeError:
        return False
    if not pull_request_in_repo(pr_url, GithubConfigs.OWNER, approved_with.name):
        return False
    return pull_request_state(approved_with, number) == "merged"


def remove_rule(repo: DataPlatformRepo, ticket_id: str, rules_entry_text: str, user_email: str, other_entries: list[str]) -> bool:
    """Remove a request's rule from the ticket's branch.

    Args:
        repo: The repository settings.
        ticket_id: The governance ticket id.
        rules_entry_text: The exact entry that was appended.
        user_email: The person the rule is for.
        other_entries: The entries of the other requests that stay on the ticket; a rule of theirs is not "unexplained".

    Returns:
        True if the rule was removed by this call; False if there was nothing to remove (an earlier attempt removed it, the branch is gone,
        or what the file holds for this person is the base branch's or another request's).

    Raises:
        RuleNotRemovableError: The entry's text is not in the file but the file holds a rule for this person that neither the base branch
            nor another request on the ticket accounts for (the branch was edited by hand), or the branch exists without the rules file;
            either way it can't be removed safely.
    """
    branch = _branch_name(ticket_id)
    found = github.try_get_file(repo, repo.rules_path, branch)
    if found is None:
        _refuse_missing_rules_file(repo, branch)
        return False
    content, sha = found
    updated = remove_rules_entry(content, rules_entry_text)
    base_content, _ = github.get_file(repo, repo.rules_path, repo.base_branch)
    # What is left must be explained too, not only what was found: a second, edited or duplicated copy would otherwise stay on the branch.
    if has_unexplained_rule(updated, user_email, [base_content, *other_entries]):
        raise RuleNotRemovableError(f"{branch} holds a rule for {user_email} that was not appended by an approval of this ticket")
    if updated == content:
        return False
    # Written against the version that was checked: a file someone edited in between is refused by GitHub (409), not overwritten, and a
    # retry reads and checks the new version.
    github.update_file(
        repo, repo.rules_path, branch, updated, f"govern: {ticket_id} Remove row filter access rule for {user_email} (cancelled)", expected_sha=sha
    )
    return True


def refresh_pull_request(
    repo: DataPlatformRepo, ticket_id: str, pr_number: int, service_principals_yaml: str | None, user_email: str, pr_title: str, pr_body: str
) -> None:
    """After a request left a ticket's pull request: commit the refreshed service principal snapshot (when there is one) and rewrite the title and body."""
    if service_principals_yaml is not None:
        github.update_file(
            repo,
            repo.service_principals_path,
            _branch_name(ticket_id),
            service_principals_yaml,
            f"govern: {ticket_id} Update service principals audit snapshot after cancelling {user_email}",
        )
    github.update_pull_request(repo, pr_number, pr_title, pr_body)


def discard_branch(repo: DataPlatformRepo, ticket_id: str, pr_number: int | None, close_pull_request: bool) -> None:
    """Delete a ticket's branch so a later request for the ticket starts from the base branch, first closing its pull request (never merging it)
    when `close_pull_request` is set. Closing a closed pull request, or deleting a missing branch, changes nothing."""
    if close_pull_request and pr_number is not None:
        github.close_pull_request(repo, pr_number)
    github.delete_branch(repo, _branch_name(ticket_id))
