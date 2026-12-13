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


class PullRequestBaseError(Exception):
    """A ticket's open pull request targets another base branch than the settings name now."""

    def __init__(self, pr_url: str, base: str):
        super().__init__(f"{pr_url} targets {base}")
        self.pr_url = pr_url
        self.base = base


class DecisionBusyError(Exception):
    """Another approval or cancel for the same ticket or the same email is running; the caller refuses instead of waiting."""
