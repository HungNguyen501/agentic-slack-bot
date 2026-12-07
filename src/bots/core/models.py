"""The bot registry's row as the rest of the app sees it."""
from dataclasses import dataclass, field

from bots.core.configs import BotsConfigs


@dataclass
class BotConfig:
    bot_id: str
    bot_token: str
    signing_secret: bytes
    enabled_skills: list[str] = field(default_factory=list)
    admin_users: frozenset[str] = field(default_factory=frozenset)
    app_id: str | None = None
    thinking_emoji: str = BotsConfigs.DEFAULT_THINKING_EMOJI
    thinking_enabled: bool = True


@dataclass(frozen=True)
class ThinkingAnimation:
    """What a bot posts while the agent works: the emoji, and whether it is animated (otherwise it stays as a static placeholder)."""

    emoji: str
    enabled: bool
