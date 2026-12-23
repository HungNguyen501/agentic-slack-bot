class AccessControlRequestError(Exception):
    """A data access or secret request that can't go on; the message is the text for the requester (a refusal or a failure)."""


class CheckUnavailableError(Exception):
    """An outside lookup behind an advisory note (GitHub, Databricks) failed or timed out; the note says it could not check."""


class RepoSettingsError(Exception):
    """The `data-platform-repo` skill is missing or its `config` block is unusable; the message says why, in words safe to show."""


class RuleNotRemovableError(Exception):
    """A request's rule can't be taken off the ticket's branch safely: it is there in another form than the one appended, or the rules file is not."""


class ServicePrincipalNotFoundError(Exception):
    """The workspace has no service principal with the recorded id (an administrator deleted it)."""


class CredentialStoreError(Exception):
    """The credentials of a service principal could not be created or written to the Databricks secret scope; the message names the status or
    the step and never carries the secret or a response body."""


class CredentialStoreUncertainError(CredentialStoreError):
    """A write to the secret scope that may or may not have happened (a timeout, a lost reply, a server error): the secret just created must
    not be revoked, since the key may already hold it."""


class PrincipalCacheError(Exception):
    """The Supabase pointer to a service principal could not be read or written. It is a cache, so callers carry on without it."""


class PullRequestBaseError(Exception):
    """A ticket's open pull request targets another base branch than the settings name now."""

    def __init__(self, pr_url: str, base: str):
        super().__init__(f"{pr_url} targets {base}")
        self.pr_url = pr_url
        self.base = base


class NothingToChangeError(Exception):
    """An approval would add nothing to the ticket's branch (the rules already hold everything asked for and no pull request is open), so there
    is nothing to open a pull request for: GitHub refuses one whose branch has no commit the base lacks."""


class DecisionBusyError(Exception):
    """Another approval or cancel for the same ticket or the same email is running; the caller refuses instead of waiting."""


class GroupRollbackError(Exception):
    """Adding a service principal to its groups failed part way, and the bot could not take it out of the groups it had been added to (`groups`,
    the names): they stay granted until someone removes them. The failure that started it is the `__cause__`."""

    def __init__(self, groups: list[str]) -> None:
        super().__init__(f"could not take the principal out of {', '.join(groups)} after a failed grant")
        self.groups = groups
