class AccessControlRequestError(Exception):
    """A data access or secret request that can't go on; the message is the text for the requester (a refusal or a failure)."""


class CheckUnavailableError(Exception):
    """An outside lookup behind an advisory note (GitHub, Databricks) failed or timed out; the note says it could not check."""


class RepoSettingsError(Exception):
    """The `data-platform-repo` skill is missing or its `config` block is unusable; the message says why, in words safe to show."""
