"""The bot registry's row as the rest of the app sees it."""
from dataclasses import dataclass, field

from domain.bots.configs import BotsConfigs


@dataclass(frozen=True)
class ThinkingAnimation:
    """What a bot posts while the agent works: the emoji, and whether it is animated (otherwise it stays as a static placeholder)."""

    emoji: str = BotsConfigs.DEFAULT_THINKING_EMOJI
    enabled: bool = True


@dataclass(frozen=True)
class BotSettings:
    """A bot's configuration, kept in its settings document. A value nobody set has its default, so a new bot's settings are `BotSettings()`:
    the default thinking animation, no routed skill, no admin and no Slack app.

    Only `thinking` can be changed through the agent (`BotSettingsChange`); the other three are set in the database.

    Attributes:
        skills: The names of the routed skills the router may pick for this bot. The always-loaded skills load for every bot whatever this holds.
        admin_users: Slack user IDs allowed to manage the bot (schedules, characters, dataset syncs, channel analysis, settings).
        app_id: The Slack app that reaches this bot; the receiver finds the bot by it and ignores the bot's own messages.
    """

    thinking: ThinkingAnimation = field(default_factory=ThinkingAnimation)
    skills: frozenset[str] = frozenset()
    admin_users: frozenset[str] = frozenset()
    app_id: str | None = None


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
    settings: BotSettings = field(default_factory=BotSettings)
