class BotNotFoundError(ValueError):
    """No active bot matches the id."""


class ThinkingAnimationError(ValueError):
    """A change to the thinking animation that can't be made; the message says why and is safe to show the admin."""
