class BotNotFoundError(ValueError):
    """No active bot matches the id."""


class ThinkingAnimationError(ValueError):
    """A change to the thinking animation that can't be made; the message says why and is safe to show the admin."""


class BotSkillsError(ValueError):
    """Skills that can't be listed or added; the message says why and is safe to show the operator."""


class MessageRateLimitedError(Exception):
    """Slack refused a message update because the token is rate-limited.

    Attributes:
        retry_after: Seconds Slack asked to wait before the next call.
    """

    def __init__(self, retry_after: float) -> None:
        super().__init__(f"rate limited, retry after {retry_after:g}s")
        self.retry_after = retry_after
