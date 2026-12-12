"""PR review reminders: find PR links in Slack, check them on GitHub, and remind in the thread of each PR still waiting."""
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import NamedTuple

from slack_sdk.errors import SlackApiError, SlackClientError

from domain.bots.models import BotConfig
from domain.characters.configs import CharactersConfigs
from domain.characters.models import Character
from domain.pr_reminders import message, queries
from domain.pr_reminders.configs import PrRemindersConfigs
from domain.pr_reminders.limits import ReminderRequestError, is_reminder_expired
from domain.pr_reminders.models import ScheduleRequest
from domain.pr_reminders.pr_links import PrLink, limit_links, links_from_messages, links_from_urls, merge_links
from domain.pr_reminders.status import Bucket, PrStatus, build_status, is_approved_or_merged
from domain.schedules.models import Schedule
from infra.clients import github, slack
from infra.db.schedules import SupabaseScheduleRepository
from service.characters import CharacterService
from shared.configs import AgentConfigs, ReminderConfig
from shared.cron import is_in_cron_window

log = logging.getLogger("agent.pr_reminders")

# Used directly: no test fakes the schedule store through a port, they patch this instance. Take it from the worker's wiring when one needs a fake.
_schedules = SupabaseScheduleRepository()


def _error_code(exc: SlackApiError) -> str | None:
    """The Slack error code of an API error, or None when Slack sent no response body."""
    return exc.response.get("error") if exc.response is not None else None


def _is_rate_limited(exc: SlackApiError) -> bool:
    return exc.response is not None and exc.response.status_code == 429


class ChannelReadError(Exception):
    """The bot can't read the channel it was asked to scan (not a member, missing history scope, …)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ScanResult(NamedTuple):
    """PR links found in Slack, and whether the scan stopped before reading the whole requested window."""

    links: list[PrLink]
    truncated: bool


@dataclass
class CheckResult:
    """Outcome of a check. `truncated` PRs were never checked and `deferred_threads` had waiting PRs but no message this run.

    `marked` counts the Slack messages that got a finished reaction (approved or closed) in this run."""

    statuses: list[PrStatus]
    truncated: int = 0
    posted: list[tuple[str, str]] = field(default_factory=list)
    failed_posts: int = 0
    deferred_threads: int = 0
    marked: int = 0

    def count(self, bucket: Bucket) -> int:
        return sum(1 for status in self.statuses if status.bucket is bucket)

    def bucket_summary(self) -> str:
        """The PR count of each bucket that has any, e.g. `waiting=2, merged=5`, for logs."""
        return ", ".join(f"{bucket.name.lower()}={n}" for bucket in Bucket if (n := self.count(bucket)))

    @property
    def waiting(self) -> int:
        return self.count(Bucket.WAITING)

    @property
    def unreadable(self) -> int:
        return self.count(Bucket.INACCESSIBLE)


def collect_links(
    bot: BotConfig,
    *,
    scope: str,
    channel: str,
    thread_ts: str,
    lookback_hours: int | None,
    typed_urls: list[str] | None = None,
    only_typed: bool = False,
) -> ScanResult:
    """Read Slack and find the PRs linked in the thread `thread_ts` (scope "thread") or in the channel's recent top-level messages (scope "channel").

    `typed_urls` are PR links typed in the request itself; they live in `thread_ts` and win over the same PR found in a message.
    With `only_typed` nothing is read from Slack: the PRs are exactly the typed ones, so a request that names a PR does not
    also pick up the other PRs of the thread it was made in.
    The result is `truncated` when the channel had more messages in the window than AgentConfigs.PR_REMINDER_MAX_MESSAGES_SCANNED.

    Raises:
        ChannelReadError: the bot can't read the channel.
    """
    if only_typed:
        return ScanResult(links_from_urls(typed_urls or [], channel, thread_ts), False)
    truncated = False
    try:
        if scope == "thread":
            messages = slack.conversations_replies(channel, thread_ts, token=bot.bot_token)
        else:
            messages, truncated = slack.conversations_history(
                channel, time.time() - lookback_hours * 3600, token=bot.bot_token, max_messages=AgentConfigs.PR_REMINDER_MAX_MESSAGES_SCANNED
            )
    except SlackApiError as exc:
        code = _error_code(exc)
        if code in PrRemindersConfigs.CHANNEL_READ_HELP:
            raise ChannelReadError(code) from exc
        raise

    finished_reactions = (AgentConfigs.PR_REMINDER_APPROVED_REACTION, AgentConfigs.PR_REMINDER_CLOSED_REACTION)
    scanned = links_from_messages(messages, channel, own_app_id=bot.settings.app_id, finished_reactions=finished_reactions)
    return ScanResult(merge_links(scanned, links_from_urls(typed_urls or [], channel, thread_ts)), truncated)


def fetch_statuses(links: list[PrLink]) -> list[PrStatus]:
    """Ask GitHub for the state of every linked PR in one query."""
    if not links:
        return []
    refs = [link.ref for link in links]
    nodes = queries.index_response(refs, github.graphql(queries.build_query(refs)))
    return [build_status(link, nodes.get(link.ref)) for link in links]


def _post(bot: BotConfig, channel: str, thread_ts: str, text: str, character: Character | None = None) -> bool:
    """Post `text` as replies in a thread, as `character` when given, backing off once on a 429. Returns False (and logs) when it couldn't be posted."""
    identity = character.slack_identity() if character else {}
    for chunk in slack.split_message(text):
        for attempt in range(2):
            try:
                slack.post_message(channel, chunk, thread_ts, token=bot.bot_token, **identity)
                break
            except SlackApiError as exc:
                if _is_rate_limited(exc) and attempt == 0:
                    time.sleep(min(float(exc.response.headers.get("Retry-After", 1)), PrRemindersConfigs.MAX_RETRY_AFTER_SECONDS))
                    continue
                log.exception("Could not post a PR reminder to %s (thread %s)", channel, thread_ts)
                return False
            except (SlackClientError, OSError):
                # A timeout or dropped connection. Raising would abandon the remaining threads, so count it as a failed
                # post; the next tick covers this thread.
                log.exception("Could not reach Slack to post a PR reminder to %s (thread %s)", channel, thread_ts)
                return False
    return True


def _reaction_for(buckets: list[Bucket | None]) -> str | None:
    """The reaction a message gets given the buckets of every PR it links, or None while it isn't finished.

    All approved or merged is the approved reaction; all closed without merging is the closed one. A mix of the two (or
    any PR still open, unchecked or unreadable) leaves the message alone, since no single emoji would be true of it.
    """
    if all(is_approved_or_merged(bucket) for bucket in buckets):
        return AgentConfigs.PR_REMINDER_APPROVED_REACTION
    if all(bucket is Bucket.CLOSED for bucket in buckets):
        return AgentConfigs.PR_REMINDER_CLOSED_REACTION
    return None


def _messages_to_mark(statuses: list[PrStatus]) -> list[tuple[str, str, str]]:
    """The (channel, message_ts, emoji) of Slack messages that should get a finished reaction, newest first.

    A message qualifies when every PR it links is finished the same way (see `_reaction_for`), so a message with one
    approved and one waiting PR isn't marked as done. That is judged on all the PRs the message links
    (`PrLink.message_refs`), not only the ones whose newest mention it is, and a PR that wasn't checked (over the limit)
    isn't finished. Messages that already have either reaction, and links that don't have a message of their own, are
    left out.
    """
    bucket_of = {status.link.ref: status.bucket for status in statuses}
    messages: dict[tuple[str, str], str] = {}
    for status in statuses:
        link = status.link
        if link.reactable and not link.reacted and link.message_refs:
            emoji = _reaction_for([bucket_of.get(ref) for ref in link.message_refs])
            if emoji:
                messages[(link.channel, link.message_ts)] = emoji
    return [(channel, message_ts, emoji) for (channel, message_ts), emoji in messages.items()]


def _mark_finished(bot: BotConfig, statuses: list[PrStatus]) -> int:
    """React to the Slack message of each finished PR, once; returns how many messages got a reaction.

    Never raises: a reaction is a nicety, so a failure is logged and must not stop the reminders. An `already_reacted`
    answer means someone beat us to it. A missing scope, a rate limit or a dropped connection ends the attempt for this
    run, since every remaining message would fail the same way; the next tick tries again.
    """
    marked = 0
    for channel, message_ts, emoji in _messages_to_mark(statuses)[: AgentConfigs.PR_REMINDER_MAX_REACTIONS_PER_RUN]:
        try:
            slack.add_reaction(channel, message_ts, emoji, token=bot.bot_token)
        except SlackApiError as exc:
            code = _error_code(exc)
            if code == "already_reacted":
                continue
            log.warning("Could not react to %s/%s (Slack error: %s)", channel, message_ts, code)
            if code in PrRemindersConfigs.STOP_REACTING_CODES or _is_rate_limited(exc):
                break
            continue
        except (SlackClientError, OSError):
            log.exception("Could not reach Slack to react to %s/%s", channel, message_ts)
            break
        marked += 1
    return marked


class _ThreadReminder(NamedTuple):
    channel: str
    thread_ts: str
    waiting: list[PrStatus]
    on_author: list[PrStatus]


def thread_key(channel: str, thread_ts: str) -> str:
    """The key a thread has in `ReminderConfig.last_reminded`."""
    return f"{channel}:{thread_ts}"


def _threads_to_remind(
    statuses: list[PrStatus], include_author_only_threads: bool, last_reminded: dict[str, float], now: datetime
) -> list[_ThreadReminder]:
    """Group PRs by thread and keep the threads worth a message, in the order to remind them.

    Threads reminded within _RECENTLY_REMINDED_SECONDS are left out. Threads with a PR waiting for review come before
    author-only ones. Within each, the thread reminded longest ago (or never) goes first, so that when more threads
    wait than fit in one run they take turns; ties go to the thread whose oldest PR has been open longest.
    """
    by_thread: dict[tuple[str, str], list[PrStatus]] = {}
    for status in statuses:
        by_thread.setdefault((status.link.channel, status.link.thread_ts), []).append(status)

    threads = []
    for (channel, thread_ts), group in by_thread.items():
        waiting = [s for s in group if s.bucket is Bucket.WAITING]
        on_author = [s for s in group if s.bucket is Bucket.WAITING_ON_AUTHOR]
        recently = now.timestamp() - last_reminded.get(thread_key(channel, thread_ts), 0.0) < PrRemindersConfigs.RECENTLY_REMINDED_SECONDS
        if (waiting or (include_author_only_threads and on_author)) and not recently:
            threads.append(_ThreadReminder(channel, thread_ts, waiting, on_author))
    return sorted(
        threads,
        key=lambda t: (not t.waiting, last_reminded.get(thread_key(t.channel, t.thread_ts), 0.0), min(s.created_at for s in t.waiting or t.on_author)),
    )


def _character_for(
    characters: CharacterService | None, channel: str, thread_ts: str, usable: list[Character] | None = None
) -> Character | None:
    return characters.character_for_feature(CharactersConfigs.FEATURE_PR_REMINDER, channel, thread_ts, usable) if characters else None


def check_and_remind(
    bot: BotConfig,
    links: list[PrLink],
    *,
    mentions: list[str],
    schedule_id: str | None = None,
    include_author_only_threads: bool = False,
    last_reminded: dict[str, float] | None = None,
    now: datetime | None = None,
    characters: CharacterService | None = None,
) -> CheckResult:
    """Check the PRs on GitHub, post one reminder in each thread that has a PR waiting for review, and mark finished ones.

    Only the PR_REMINDER_MAX_PRS_CHECKED most recently mentioned PRs are checked (the rest are counted in
    `truncated`, so a caller can't conclude "nothing is waiting"), and only PR_REMINDER_MAX_THREADS_POSTED threads get
    a message per call (the rest are `deferred_threads`).

    Finished PRs (approved or merged, or closed without merging) also get a reaction on their own Slack message (see
    `_messages_to_mark`), whether or not anything is posted, so the thread shows at a glance which PRs are done.

    `mentions` are the Slack user IDs to ping. `schedule_id` is set for a recurring reminder, so the message says how
    to stop it. `include_author_only_threads` also posts, without a ping, in threads whose only news is "changes
    requested": a one-off check wants that, a recurring one would repeat it every run. `last_reminded` (see
    ReminderConfig) decides which threads go first when there are more than fit in one run, and keeps a thread that was
    reminded moments ago from being reminded again. `characters` gives each thread its voice and sender identity: a thread
    keeps the character it has, so reminders and replies there stay in one voice; without it the default voice is used.

    Raises:
        httpx.HTTPError, queries.GithubQueryError: GitHub couldn't be queried. Nothing is posted in that case.
    """
    links, truncated = limit_links(links, AgentConfigs.PR_REMINDER_MAX_PRS_CHECKED)
    statuses = fetch_statuses(links)
    now = now or datetime.now(UTC)

    threads = _threads_to_remind(statuses, include_author_only_threads, last_reminded or {}, now)
    cap = AgentConfigs.PR_REMINDER_MAX_THREADS_POSTED
    result = CheckResult(statuses, truncated, deferred_threads=max(0, len(threads) - cap))
    # Read once for the whole run: each thread then only asks the thread store which character it has.
    usable = characters.usable_characters() if characters and threads else None
    for thread in threads[:cap]:
        if result.posted or result.failed_posts:
            time.sleep(PrRemindersConfigs.POST_GAP_SECONDS)
        character = _character_for(characters, thread.channel, thread.thread_ts, usable)
        voice = message.PrReminderVoice.from_character(character)
        text = message.render_thread_message(thread.waiting, thread.on_author, mentions=mentions, now=now, schedule_id=schedule_id, voice=voice)
        if _post(bot, thread.channel, thread.thread_ts, text, character):
            result.posted.append((thread.channel, thread.thread_ts))
        else:
            result.failed_posts += 1
    result.marked = _mark_finished(bot, statuses)
    return result


def _end_reminder(bot: BotConfig, schedule_id: str, config: ReminderConfig, status: str, note: str, character: Character | None = None) -> None:
    """Soft-delete the reminder, then say why in its origin thread. Ending first, so a Slack failure can't leave it firing."""
    _schedules.set_schedule_status(schedule_id, status)
    _post(bot, config.origin_channel, config.origin_thread_ts, note, character)


def save_progress(schedule_id: str, config: ReminderConfig, result: CheckResult, now: datetime) -> None:
    """Persist when each thread last was reminded, writing only when something changed."""
    waiting_threads = {thread_key(s.link.channel, s.link.thread_ts) for s in result.statuses if s.bucket is Bucket.WAITING}
    last_reminded = {key: at for key, at in config.last_reminded.items() if key in waiting_threads}
    last_reminded |= {thread_key(channel, thread_ts): now.timestamp() for channel, thread_ts in result.posted}
    if last_reminded != config.last_reminded:
        _schedules.merge_schedule_config(schedule_id, {"last_reminded": last_reminded})


def _load_reminder(schedule_id: str) -> tuple[Schedule, ReminderConfig] | None:
    """The active reminder and its config, or None when there is nothing to run: it is gone or already ended, or its
    config is malformed (which ends it)."""
    schedule = _schedules.get_schedule(schedule_id)
    if schedule is None or schedule.kind != "pr_reminder" or schedule.status != "active":
        log.info("PR reminder %s is gone or no longer active — skipping", schedule_id)
        return None
    try:
        return schedule, ReminderConfig.from_dict(schedule.config)
    except ValueError:
        log.exception("PR reminder %s has a malformed config — ending it", schedule_id)
        _schedules.set_schedule_status(schedule_id, "completed")
        return None


def run_reminder(bot: BotConfig, schedule_id: str, now: datetime | None = None, characters: CharacterService | None = None) -> None:
    """Run one tick of a recurring PR reminder: remind in the threads of PRs waiting for review, or end the reminder.

    When it may run is the schedule's cron (hours and days included, in the row's timezone), so every tick that gets
    here posts. The reminder ends (soft delete) only when the time limit the requester asked for has passed, when its
    config is malformed, or when the bot can no longer read the channel. Otherwise it keeps watching, even when nothing
    is waiting, since a PR can be shared later.

    A transient GitHub or Slack read failure propagates and fails the job; the reminder stays active and the next tick
    tries again. The scheduler doesn't retry reminder jobs: a retry after posting would repeat the mentions.

    `characters` gives each thread its voice (see `check_and_remind`); the closing notes use the origin thread's character.
    """
    now = now or datetime.now(UTC)

    loaded = _load_reminder(schedule_id)
    if loaded is None:
        return
    schedule, config = loaded

    if is_reminder_expired(config.expires_at, now):
        character = _character_for(characters, config.origin_channel, config.origin_thread_ts)
        voice = message.PrReminderVoice.from_character(character)
        _end_reminder(bot, schedule_id, config, "expired", message.render_expired_note(schedule_id, voice), character)
        return

    try:
        scan = collect_links(
            bot, scope=config.scope, channel=schedule.channel, thread_ts=config.origin_thread_ts, lookback_hours=config.lookback_hours
        )
    except ChannelReadError as exc:
        log.warning("PR reminder %s can't read %s (%s) — ending it", schedule_id, schedule.channel, exc.code)
        character = _character_for(characters, config.origin_channel, config.origin_thread_ts)
        voice = message.PrReminderVoice.from_character(character)
        _end_reminder(bot, schedule_id, config, "completed", message.render_unreadable_note(schedule_id, exc.code, voice), character)
        return

    result = check_and_remind(
        bot, scan.links, mentions=list(config.mentions), schedule_id=schedule.id, last_reminded=config.last_reminded, now=now, characters=characters
    )
    log.info(
        "PR reminder %s: %d PR(s) checked (%s), posted in %d thread(s), marked %d finished",
        schedule.id, len(result.statuses), result.bucket_summary() or "none", len(result.posted), result.marked,
    )
    save_progress(schedule.id, config, result, now)


def thread_permalinks(bot: BotConfig, posted: list[tuple[str, str]]) -> list[str]:
    """Slack links to the threads a check posted in; a thread whose permalink Slack won't give is left out."""
    links = []
    for channel, thread_ts in posted:
        try:
            links.append(f"<{slack.get_permalink(channel, thread_ts, token=bot.bot_token)}|thread>")
        except SlackApiError:
            log.warning("Could not get a permalink for %s/%s", channel, thread_ts)
    return links


class FirstCheck(NamedTuple):
    """The check that follows scheduling. `result` is None when it did not run because now is outside the hours and days of the cron;
    `progress_saved` is False when reminders went out but their progress could not be saved."""

    result: CheckResult | None
    scan_truncated: bool
    progress_saved: bool


class ScheduledReminder(NamedTuple):
    """What scheduling a reminder did. `existing` is set when an equal reminder was already there: nothing was created, posted or checked."""

    schedule_id: str
    existing: Schedule | None
    first_check: FirstCheck | None


def _first_check(
    bot: BotConfig, request: ScheduleRequest, config: ReminderConfig, schedule_id: str, thread_ts: str, characters: CharacterService
) -> FirstCheck:
    """Run the check that follows scheduling and post any first reminders.

    Outside the hours and days the cron describes nothing is read or posted: the first tick inside them does it, so
    scheduling at night doesn't ping anyone.

    Raises only before anything is posted (Slack can't be read, GitHub can't be queried): `check_and_remind` handles
    its own post failures. A failure to save progress afterwards is reported in the result instead, because by then
    reminders may be out and the schedule they name must stay.
    """
    now = datetime.now(UTC)
    if not is_in_cron_window(request.cron, request.timezone, now):
        return FirstCheck(None, False, True)

    scan = collect_links(bot, scope=request.scope, channel=request.channel, thread_ts=thread_ts, lookback_hours=request.lookback_hours)
    result = check_and_remind(bot, scan.links, mentions=request.mentions, schedule_id=schedule_id, characters=characters)
    try:
        save_progress(schedule_id, config, result, now)
    except Exception:
        log.exception("Could not save the progress of PR reminder %s after its first check", schedule_id)
        return FirstCheck(result, scan.truncated, False)
    return FirstCheck(result, scan.truncated, True)


def schedule_reminder(bot: BotConfig, request: ScheduleRequest, user_id: str | None, channel: str, thread_ts: str, characters: CharacterService) -> ScheduledReminder:
    """Store a recurring PR reminder and, if now is inside its hours, run its first check.

    The schedule is kept even when nothing is waiting yet, since a PR can be shared later. The row goes in before the first
    check posts, so the schedule id in those messages is real, and comes out again if that check fails.

    Args:
        request: The checked request; `request.channel` is the channel to watch and `channel` / `thread_ts` where it was made.

    Raises:
        ReminderRequestError: the channel already has the most active reminders it may.
    """
    expires_at = datetime.now(UTC).timestamp() + request.expires_in_hours * 3600 if request.expires_in_hours else None
    config = ReminderConfig(request.scope, channel, thread_ts, tuple(request.mentions), request.lookback_hours, user_id, expires_at=expires_at)

    schedule_id = str(uuid.uuid4())
    quota = AgentConfigs.PR_REMINDER_MAX_ACTIVE_PER_CHANNEL
    added = _schedules.add_pr_reminder(
        schedule_id, request.cron, request.channel, config.label(), bot.bot_id, config.to_dict(), max_active=quota, timezone=request.timezone
    )
    if added is None:
        raise ReminderRequestError(f"This channel already has {quota} active PR reminders. Remove one first.")
    if not added.created:
        return ScheduledReminder(added.schedule.id, added.schedule, None)
    try:
        first = _first_check(bot, request, config, schedule_id, thread_ts, characters)
    except Exception:
        _schedules.remove_schedule(schedule_id, bot_id=bot.bot_id)
        raise
    return ScheduledReminder(schedule_id, None, first)
