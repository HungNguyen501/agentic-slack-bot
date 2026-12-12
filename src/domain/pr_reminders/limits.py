"""Limits on PR reminders: how often one may run and how long it lives. Pure, no I/O."""
from collections.abc import Iterable
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from domain.pr_reminders.configs import PrRemindersConfigs
from shared.configs import AgentConfigs
from shared.cron import CronError, validate_cron


class ReminderRequestError(ValueError):
    """A request to check or schedule PR reminders can't be honoured; the message is fit to show the user."""


def validate_reminder_cron(cron: str, now: datetime | None = None) -> None:
    """Reject cron expressions that are malformed or can fire more often than the minimum interval.

    Raises:
        ReminderRequestError: with a message fit to show the admin.
    """
    try:
        validate_cron(cron, AgentConfigs.PR_REMINDER_MIN_INTERVAL_MINUTES, "A PR reminder", now)
    except CronError as exc:
        raise ReminderRequestError(str(exc)) from exc


def is_reminder_expired(expires_at: float | None, now: datetime) -> bool:
    """Whether a reminder with a time limit (`ReminderConfig.expires_at`, unix time) has reached it; one without never expires."""
    return expires_at is not None and now.timestamp() >= expires_at


def parse_timezone(value: object) -> str:
    """The IANA timezone name a reminder's cron is written in, defaulting to Vietnam time when none is given.

    Raises:
        ReminderRequestError: the value isn't a known timezone name.
    """
    if value is None or value == "":
        return AgentConfigs.PR_REMINDER_DEFAULT_TIMEZONE
    unknown = ReminderRequestError(f"'{value}' is not a timezone name I know. Use an IANA name such as Asia/Ho_Chi_Minh or UTC.")
    if not isinstance(value, str):
        raise unknown
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise unknown from exc
    return value


def parse_mentions(values: Iterable[object]) -> list[str]:
    """Turn the mentions an LLM passed into distinct Slack user IDs, in order.

    Raises:
        ReminderRequestError: a value isn't a user mention, or there are more than the limit.
    """
    user_ids: dict[str, None] = {}
    for value in values:
        match = PrRemindersConfigs.USER_MENTION_RE.fullmatch(value.strip()) if isinstance(value, str) else None
        if match is None:
            raise ReminderRequestError(f"I can only remind people by @mention, and '{value}' isn't one. Mention each person as @name.")
        user_ids[match.group(1) or match.group(2)] = None
    if len(user_ids) > AgentConfigs.PR_REMINDER_MAX_MENTIONS:
        raise ReminderRequestError(f"I can remind at most {AgentConfigs.PR_REMINDER_MAX_MENTIONS} people at once.")
    return list(user_ids)
