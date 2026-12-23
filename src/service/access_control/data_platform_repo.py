"""Access-control edits to the data-platform repo: rules_v2.yaml / service_principals.yaml on a per-ticket branch and PR."""
import logging
import re
from collections.abc import Callable
from datetime import datetime
from typing import NamedTuple

from domain.access_control.access_control_rules import format_rules_entry, has_rule_for_principal, rule_emails
from domain.access_control.access_request_pr import PrEntry, build_pr
from domain.access_control.access_request_submission import VerifiedAccessRequest
from domain.access_control.cancel_plan import pull_request_in_repo, pull_request_number
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError, NothingToChangeError, PullRequestBaseError, RepoSettingsError, RuleNotRemovableError
from domain.access_control.repo_settings import DataPlatformRepo, parse_repo_settings
from domain.access_control.rule_edits import has_unexplained_rule, has_unreadable_rule, rule_values, upsert_rule, withdraw_rule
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


def _rules_text(repo: DataPlatformRepo, ticket_id: str) -> str:
    """The rules file the approval edits: the ticket's branch when it exists (an approval upserts into the branch, which may have been edited
    since it was made), else the base branch."""
    found = github.try_get_file(repo, repo.rules_path, _branch_name(ticket_id))
    return found[0] if found else github.get_file(repo, repo.rules_path, repo.base_branch)[0]


def _refusal(content: str, email: str, simulate: Callable[[str], object]) -> str | None:
    """The reply that refuses an approval for this email because of the rules text, or None: a rule of the email with lists that are not
    texts, else whatever makes `simulate(content)` raise (a text that is not rules YAML, one a rule can't be written into)."""
    try:
        if has_unreadable_rule(content, email):
            return AccessControlConfigs.APPROVE_RULES_UNREADABLE
        simulate(content)
    except CheckUnavailableError:
        return AccessControlConfigs.APPROVE_RULES_NOT_EDITABLE
    return None


def rules_problem_before_principal(repo: DataPlatformRepo, ticket_id: str, email: str) -> str | None:
    """Why an approval for this email would fail at the rules file whatever name the principal resolves to, as the reply that refuses it (a
    template for `id`, `path`, `base`, `email`), or None. It is for the pre-flight, which runs before the principal is resolved, so it checks only
    what the identity can't change: a file that is not YAML, a rule of the email whose groups or tags can't be read as lists of texts (a cancel
    could not take an approval back), and, for an email with no rule at all, a file a rule can't be appended to (`rules: []`). An email that has a
    rule may be edited under the resolved identity, so `rules_problem` decides that once it is known."""

    def append_possible(content: str) -> None:
        if email.strip().lower() not in rule_emails(content):
            upsert_rule(content, _probe(ticket_id, email))

    return _refusal(_rules_text(repo, ticket_id), email, append_possible)


def rules_problem(repo: DataPlatformRepo, verified: VerifiedAccessRequest) -> str | None:
    """Why an approval of this request, under the identity of the principal it resolved to, would fail at the rules file: the reply that refuses it
    (as in `rules_problem_before_principal`), or None. The request is tried as the publication will write it: edited into the rule with its
    identity, else appended, which a flow `rules:` list or a file ending with another key doesn't allow."""
    return _refusal(_rules_text(repo, verified.ticket_id), verified.user_email, lambda content: upsert_rule(content, verified))


def _probe(ticket_id: str, email: str) -> VerifiedAccessRequest:
    """A request for this email with an identity no rule has, to see whether a rule can be appended to a file."""
    return VerifiedAccessRequest(
        ticket_id=ticket_id,
        display_name="probe",
        user_email=email,
        principal="probe",
        filter_column="probe",
        allowed_value="probe",
        scope_column="probe",
        scope_value="probe",
        principal_type="probe",
    )


def refresh_stale_branch(repo: DataPlatformRepo, ticket_id: str) -> None:
    """Move the ticket's kept branch to the base branch's current commit when it has no commit the base lacks (call it when no pull request is
    open). Left as it is, the rules an approval reads from it would be those of the day it was made: a tag the base removed since would look
    granted. A fast-forward only: a branch someone pushed to meanwhile is refused by GitHub and kept as it is."""
    branch = _branch_name(ticket_id)
    if github.branch_exists(repo, branch) and github.commits_ahead(repo, repo.base_branch, branch) == 0:
        github.fast_forward_branch(repo, branch)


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
    verified: VerifiedAccessRequest,
    service_principals_yaml: str | None,
    pr_title: str,
    pr_body: str,
) -> str:
    """Add a row-filter rule (and optionally replace the SP audit snapshot) and open a PR.

    The rule is upserted (`upsert_rule`): when the branch's file already has a rule with the same key (display name, email, principal, filter
    and scope columns and values, principal type) the groups and tags of the request are added to it, each value once; otherwise the rule is
    appended.

    Multiple approved requests can share a ticket_id (hence the same branch/PR) — e.g. one
    ticket covering access for two different users — each lands as its own commit (tagged with
    its user_email) and the PR's title/body are refreshed to cover all of them. So the rules to upsert into are
    always read from the *branch* (which already reflects any earlier requests' changes),
    never from `main`. A freshly created branch is itself an exact copy of main, so this is
    never missing the file. Retry-safety for re-approving the *same* request comes from the upsert itself: a rule that already holds
    every value of the request is left as it is, so RQ retrying this call, or a reviewer re-sending "approve", changes nothing.
    Branch creation and PR creation are both check-then-create. When the call fails before a pull request is known to be open, the files this
    attempt wrote are put back (`_take_back`), and a pull request that GitHub created while its reply was lost is used instead of failing.

    Args:
        repo: The repository, base branch and files (`repo_settings()`).
        ticket_id: The governance ticket id — determines the branch name
            ("govern/<ticket_id>", sanitized for git ref safety).
        verified: The approved request; its `user_email` is included in each commit message
            ("govern: <ticket_id> <content of changes> <user_email>") to identify the update.
        service_principals_yaml: Full replacement content for service_principals.yaml, or None
            to leave that file untouched (the "Users" principal_type path never touches it).
        pr_title: Pull request title.
        pr_body: Pull request body (already filled from the PR template, consolidated across
            every approved request on the ticket). Overwrites an already-open PR's body.

    Returns:
        The opened (or already-open) pull request's html_url.

    Raises:
        NothingToChangeError: Nothing was written and the branch's rules equal the base branch's, with no pull request open: there is nothing to
            open one for (a request for values the rules already hold).
    """
    branch = _branch_name(ticket_id)
    existing = check_open_pull_request(repo, ticket_id)
    github.ensure_branch(repo, branch)

    # The rule is written last: once it is on the branch of an open pull request it can be merged, so nothing that can still fail may come after
    # it but the refresh of the pull request's text, which `_ensure_pull_request` tolerates. Whatever this attempt wrote is taken back when it
    # fails before the pull request is known to be open (`_take_back`): the caller then undoes the principal and the groups, and a branch that
    # kept the rule or the snapshot would publish a state nothing grants, to the next request on the ticket.
    written: list[_Written] = []
    try:
        if service_principals_yaml is not None:
            _write_snapshot(
                repo, branch, service_principals_yaml, f"govern: {ticket_id} Update service principals audit snapshot for {verified.user_email}", written
            )
        _upsert_branch_rule(repo, branch, ticket_id, verified, written)
        return _ensure_pull_request(repo, branch, ticket_id, existing, bool(written), pr_title, pr_body)
    except Exception:
        _take_back(repo, branch, ticket_id, written)
        raise


class _Written(NamedTuple):
    """A file this attempt is writing on the ticket's branch: what it held before (None: it did not exist) and what the write puts there. Recorded
    before the write is sent, since a write can commit and still fail on the way back."""

    path: str
    before: str | None
    after: str


def _upsert_branch_rule(repo: DataPlatformRepo, branch: str, ticket_id: str, verified: VerifiedAccessRequest, written: list[_Written]) -> None:
    """Upsert the request's rule into the branch's rules file and commit it when the text changed, noting the write in `written` first."""
    current, sha = github.get_file(repo, repo.rules_path, branch)
    upserted = upsert_rule(current, verified)
    if upserted.duplicated:
        log.warning("Ticket %s: %s has a rule with this request's identity that can't be edited; the request was added as another rule", ticket_id, repo.rules_path)
    if upserted.text == current:
        return
    written.append(_Written(repo.rules_path, current, upserted.text))
    github.update_file(
        repo,
        repo.rules_path,
        branch,
        upserted.text,
        f"govern: {ticket_id} Add/ update row filter access rule for {verified.user_email}",
        expected_sha=sha,
    )


def _ensure_pull_request(
    repo: DataPlatformRepo, branch: str, ticket_id: str, existing: tuple[str, int] | None, wrote: bool, pr_title: str, pr_body: str
) -> str:
    """Refresh the ticket's open pull request, or open one; raises `NothingToChangeError` when there is nothing to open one for."""
    # The pull request found at the start can be merged or closed while the files are written; one that no longer is open has not taken the rule,
    # which is on the branch only, so a new one is opened for it below.
    if existing and pull_request_state(repo, existing[1]) == "open":
        url, number = existing
        try:
            github.update_pull_request(repo, number, pr_title, pr_body)
        except Exception:  # an httpx error can't be named in this layer
            # The rule is already on the branch of this open pull request, so it can be merged as it stands: failing here would have the approval
            # take back the groups and the principal while the rule stays mergeable. Only the title and body are stale, until the next refresh.
            log.exception("Ticket %s: could not refresh the title and body of pull request %s; the rule is on its branch", ticket_id, url)
        return url
    # GitHub refuses a pull request whose head has no commit the base lacks. A branch kept after an earlier request may still have some (a rule or
    # a snapshot written then), and one that has none may be behind a base that moved on since, which a comparison of file contents would miss.
    if not wrote and github.commits_ahead(repo, repo.base_branch, branch) == 0:
        raise NothingToChangeError(ticket_id)
    try:
        return github.create_pull_request(repo, pr_title, branch, pr_body)
    except Exception:  # an httpx error can't be named in this layer
        # A reply lost after GitHub created the pull request is not a failure: the rule is in it, and the approval must be recorded against it.
        created = github.find_open_pull_request(repo, branch)
        if created is not None and created[2] == repo.base_branch:
            log.warning("Ticket %s: creating the pull request failed but %s is open on the branch; using it", ticket_id, created[0])
            return created[0]
        raise


def _write_snapshot(repo: DataPlatformRepo, branch: str, content: str, message: str, written: list[_Written]) -> None:
    """Replace the principals snapshot on the branch unless it already holds `content`, noting the write in `written` first. Written against the
    version read, so a change made to the file since is refused, not overwritten."""
    current = github.try_get_file(repo, repo.service_principals_path, branch)
    if current is not None and current[0] == content:
        return
    written.append(_Written(repo.service_principals_path, current[0] if current else None, content))
    github.update_file(repo, repo.service_principals_path, branch, content, message, expected_sha=current[1] if current else None)


def _take_back(repo: DataPlatformRepo, branch: str, ticket_id: str, written: list[_Written]) -> None:
    """Put the files this attempt wrote back to what they held, last write first. Best effort: the failure being handled goes on, and a file left
    behind is logged (a restore that fails) and rewritten by the next request on the ticket."""
    for item in reversed(written):
        try:
            _take_back_file(repo, branch, ticket_id, item)
        except Exception:  # an httpx error can't be named in this layer
            log.exception("Ticket %s: could not restore %s on %s after a failed approval", ticket_id, item.path, branch)


def _take_back_file(repo: DataPlatformRepo, branch: str, ticket_id: str, item: _Written) -> None:
    """Restore one file, only if it still holds what this attempt wrote (a write whose reply was lost may or may not have landed). A file that
    holds what it held before has nothing to undo; one that holds anything else was changed by someone since, and is left as it is."""
    found = github.try_get_file(repo, item.path, branch)
    now = found[0] if found else None
    if now == item.before:
        return
    if found is None or now != item.after:
        log.error("Ticket %s: %s on %s was changed by someone else since this attempt wrote it; it was not restored", ticket_id, item.path, branch)
        return
    if item.before is None:
        github.delete_file(repo, item.path, branch, f"govern: {ticket_id} Remove {item.path} after a failed approval", expected_sha=found[1])
    else:
        github.update_file(repo, item.path, branch, item.before, f"govern: {ticket_id} Restore {item.path} after a failed approval", expected_sha=found[1])


def pull_request_state(repo: DataPlatformRepo, pr_number: int) -> str:
    """The state of a pull request: "open", "closed" (not merged) or "merged"."""
    state, merged = github.get_pull_request(repo, pr_number)
    return "merged" if merged else state


def rule_in_open_pull_request(repo: DataPlatformRepo, ticket_id: str, verified: VerifiedAccessRequest) -> bool:
    """Whether the ticket's open pull request already carries every group and tag of the request in a rule with its key: published, so what
    grants it (the principal and its groups) must not be taken back. False when there is no open pull request or its rules can't be read."""
    branch = _branch_name(ticket_id)
    if github.find_open_pull_request(repo, branch) is None:
        return False
    content, _ = github.get_file(repo, repo.rules_path, branch)
    try:
        found = rule_values(content, verified)
    except CheckUnavailableError:
        return False
    return found is not None and set(verified.groups) <= set(found[0]) and set(verified.tags) <= set(found[1])


def merged_publication(repo: DataPlatformRepo, ticket_id: str, verified: VerifiedAccessRequest, since: datetime) -> str | None:
    """The url of the ticket's merged pull request, opened at or after `since` (when the request was made: a ticket id can be reused, and an
    earlier use's pull request is no publication of this request), whose result, read at the commit it produced, already holds every group and tag of the request
    in a rule with its key: an earlier attempt published the request and failed to record it, and the pull request was merged since. None when
    there is no such pull request, or it can't be told (no merge commit, no rules file there)."""
    found = github.find_landed_pull_request(repo, _branch_name(ticket_id), since)
    if found is None:
        return None
    sha = github.result_commit_sha(repo, found[1])
    merged = github.try_get_file(repo, repo.rules_path, sha) if sha else None
    if merged is None:
        return None
    try:
        values = rule_values(merged[0], verified)
    except CheckUnavailableError:
        return None
    if values is None or not set(verified.groups) <= set(values[0]) or not set(verified.tags) <= set(values[1]):
        return None
    return found[0]


def granted_by_others(repo: DataPlatformRepo, verified: VerifiedAccessRequest, others: list[VerifiedAccessRequest]) -> bool:
    """Whether everything a request asks for is also granted without it: a rule with its key on the base branch, together with the other
    requests on the pull request, holds all of its groups and tags (so a cancel has nothing to take off, and an approval that added nothing
    must not be undone). False when no rule has the key, even for a request that asks for nothing: its rule would be one the approval appended.
    True when the base branch's rules can't be read: absence can't be verified."""
    base_content, _ = github.get_file(repo, repo.rules_path, repo.base_branch)
    try:
        kept = _kept_values(base_content, verified, others)
    except CheckUnavailableError:
        return True
    return kept is not None and set(verified.groups) <= set(kept[0]) and set(verified.tags) <= set(kept[1])


def _kept_values(base_content: str, verified: VerifiedAccessRequest, others: list[VerifiedAccessRequest]) -> tuple[list[str], list[str]] | None:
    """The groups and tags that stay in a request's rule when the request is taken back: the base branch's rule with its key, and the other
    requests' with it. None when nothing else has a rule with this key."""
    found = rule_values(base_content, verified)
    groups: list[str] = list(found[0]) if found else []
    tags: list[str] = list(found[1]) if found else []
    for other in others:
        if other.rule_key() == verified.rule_key():
            found = found or ([], [])
            groups += [g for g in other.groups if g not in groups]
            tags += [t for t in other.tags if t not in tags]
    return (groups, tags) if found is not None else None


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


def remove_rule(repo: DataPlatformRepo, ticket_id: str, verified: VerifiedAccessRequest, others: list[VerifiedAccessRequest]) -> bool:
    """Take what a request added off the ticket's branch: its groups and tags, except those the base branch or another request grants, and the
    whole rule when it is left with nothing and nothing else has it. When everything it asked for is granted by others, this only checks the branch.

    Args:
        repo: The repository settings.
        ticket_id: The governance ticket id.
        verified: The request being cancelled.
        others: The other approved requests on the pull request; what they ask for stays, and a rule of theirs is not "unexplained".

    Returns:
        True if the file was changed by this call; False if there was nothing to take off (an earlier attempt did it, the branch is gone, or
        everything the request asked for is also granted by the base branch or another request).

    Raises:
        RuleNotRemovableError: The file holds, for this person, a rule or values that neither the base branch nor another request on the
            ticket accounts for (the branch was edited by hand), a rule that can't be edited safely, or the branch exists without the rules
            file; either way it can't be changed safely.
    """
    branch = _branch_name(ticket_id)
    found = github.try_get_file(repo, repo.rules_path, branch)
    if found is None:
        _refuse_missing_rules_file(repo, branch)
        return False
    content, sha = found
    base_content, _ = github.get_file(repo, repo.rules_path, repo.base_branch)
    try:
        updated = withdraw_rule(content, verified, _kept_values(base_content, verified, others))
    except CheckUnavailableError as exc:
        raise RuleNotRemovableError(f"{repo.rules_path} can't be read as the rules of {branch}") from exc
    # What is left must be explained too, not only what was found: an edited, duplicated or hand-added value would otherwise stay on the branch.
    explained = [base_content, *(format_rules_entry(other) for other in others)]
    if has_unexplained_rule(updated, verified.user_email, explained):
        raise RuleNotRemovableError(f"{branch} holds a rule for {verified.user_email} that was not added by an approval of this ticket")
    if updated == content:
        return False
    # Written against the version that was checked: a file someone edited in between is refused by GitHub (409), not overwritten, and a
    # retry reads and checks the new version.
    github.update_file(
        repo,
        repo.rules_path,
        branch,
        updated,
        f"govern: {ticket_id} Remove row filter access rule for {verified.user_email} (cancelled)",
        expected_sha=sha,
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
