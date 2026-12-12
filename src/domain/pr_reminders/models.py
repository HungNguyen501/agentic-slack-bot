"""What a request to schedule a PR reminder asks for, once its arguments are checked."""
from typing import NamedTuple


class ScheduleRequest(NamedTuple):
    scope: str
    cron: str
    channel: str
    lookback_hours: int | None
    mentions: list[str]
    expires_in_hours: int | None
    timezone: str
