class AccessControlRequestError(Exception):
    """A data access or secret request that can't go on; the message is the text for the requester (a refusal or a failure)."""


class CheckUnavailableError(Exception):
    """An outside lookup behind an advisory note (GitHub, Databricks) failed or timed out; the note says it could not check."""


class RepoSettingsError(Exception):
    """The `data-platform-repo` skill is missing or its `config` block is unusable; the message says why, in words safe to show."""


class RuleNotRemovableError(Exception):
    """A request's rule is still on the ticket's branch but its text no longer matches what was appended, so it can't be removed safely."""


class DecisionBusyError(Exception):
    """Another approval or cancel for the same ticket or the same email is running; the caller refuses instead of waiting."""
