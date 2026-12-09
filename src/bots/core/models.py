"""The bot registry's row as the rest of the app sees it."""
from dataclasses import dataclass, field

from bots.core.configs import BotsConfigs


@dataclass(frozen=True)
class ThinkingAnimation:
    """What a bot posts while the agent works: the emoji, and whether it is animated (otherwise it stays as a static placeholder)."""

    emoji: str = BotsConfigs.DEFAULT_THINKING_EMOJI
    enabled: bool = True


@dataclass(frozen=True)
class BotSettings:
    """What an admin can set on a bot. A setting nobody changed has its default, so a new bot's settings are `BotSettings()`."""

    thinking: ThinkingAnimation = field(default_factory=ThinkingAnimation)


@dataclass(frozen=True)
class ThinkingChange:
    """A change to the thinking animation: only the values given (None keeps a value), or `reset` for the defaults."""

    emoji: str | None = None
    enabled: bool | None = None
    reset: bool = False


@dataclass(frozen=True)
class BotSettingsChange:
    """A change to a bot's settings. It has one field per setting that can change; with a second setting, each becomes optional (None
    meaning it is left alone) and the repository builds its update from the fields present."""

    thinking: ThinkingChange


@dataclass
class BotConfig:
    bot_id: str
    bot_token: str
    signing_secret: bytes
    enabled_skills: list[str] = field(default_factory=list)
    admin_users: frozenset[str] = field(default_factory=frozenset)
    app_id: str | None = None
    settings: BotSettings = field(default_factory=BotSettings)
