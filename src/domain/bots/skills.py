"""Which skills a bot's `settings.skills` list may be given, and what a change to it did."""
from dataclasses import dataclass


@dataclass(frozen=True)
class BotSummary:
    bot_id: str
    active: bool
    skills: frozenset[str]
    admin_users: frozenset[str]


@dataclass(frozen=True)
class SkillsAdded:
    """What adding skills to a bot changed: the names added, those left out and why, and the bot's list afterwards."""

    added: tuple[str, ...]
    already: tuple[str, ...]
    always_loaded: tuple[str, ...]
    skills: tuple[str, ...]
