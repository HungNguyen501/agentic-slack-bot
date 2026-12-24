"""What the agent loop needs from whoever runs its tool calls."""
from collections.abc import Mapping
from typing import Protocol

from domain.agent.tools import UnattendedRun
from domain.bots.models import BotConfig


class ToolRunner(Protocol):
    """Runs one tool call the model asked for and returns the text handed back to the model."""

    def __call__(
        self,
        name: str,
        args: dict,
        user_id: str | None,
        admin_users: frozenset[str],
        bot: BotConfig,
        channel: str,
        thread_ts: str,
        unattended: UnattendedRun | None,
        linear_connection_ids: Mapping[str, str],
    ) -> str: ...
