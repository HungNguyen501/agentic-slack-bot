"""Bot registry in the Supabase bots table; the token and signing secret are read from Supabase Vault."""
import logging
from collections.abc import Callable
from typing import Any

from psycopg.types.json import Jsonb

from domain.bots.configs import BotsConfigs
from domain.bots.errors import BotNotFoundError
from domain.bots.models import BotConfig, BotSettings, BotSettingsChange, ThinkingAnimation
from domain.bots.skills import BotSummary
from infra.db.connection import connect

log = logging.getLogger("bots.infra")


def _stored(bot_id: str, document: dict, key: str, is_valid: Callable[[Any], bool], default: Any, problem: str) -> Any:
    """The value of `key` in a thinking object, or the default when it is absent or unusable (an unusable one is logged)."""
    if key not in document:
        return default
    if is_valid(document[key]):
        return document[key]
    log.warning("Bot %s: settings.%s.%s is %s, using the default", bot_id, BotsConfigs.SETTINGS_THINKING_KEY, key, problem)
    return default


def _thinking_from_document(bot_id: str, document: Any) -> ThinkingAnimation:
    default = ThinkingAnimation()
    if document is None:
        return default
    if not isinstance(document, dict):
        log.warning("Bot %s: settings.%s is not an object, using the defaults", bot_id, BotsConfigs.SETTINGS_THINKING_KEY)
        return default
    return ThinkingAnimation(
        emoji=_stored(
            bot_id, document, BotsConfigs.SETTINGS_EMOJI_KEY,
            lambda value: isinstance(value, str) and BotsConfigs.THINKING_EMOJI_RE.fullmatch(value) is not None,
            default.emoji, "not a Slack emoji shortcode",
        ),
        enabled=_stored(bot_id, document, BotsConfigs.SETTINGS_ENABLED_KEY, lambda value: isinstance(value, bool), default.enabled, "not true or false"),
    )


def _texts_from_document(bot_id: str, document: dict, key: str) -> frozenset[str]:
    """The list of texts under `key`, or an empty set when it is absent or is not a list of texts (the latter is logged)."""
    if key not in document:
        return frozenset()
    value = document[key]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return frozenset(value)
    log.warning("Bot %s: settings.%s is not a list of texts, using an empty list", bot_id, key)
    return frozenset()


def _app_id_from_document(bot_id: str, document: dict) -> str | None:
    key = BotsConfigs.SETTINGS_APP_ID_KEY
    if key not in document:
        return None
    value = document[key]
    if isinstance(value, str) and value:
        return value
    log.warning("Bot %s: settings.%s is not a non-empty text, so no Slack app reaches the bot", bot_id, key)
    return None


def _settings_from_document(bot_id: str, document: Any) -> BotSettings:
    if not isinstance(document, dict):
        log.warning("Bot %s: settings is not an object, using the defaults", bot_id)
        return BotSettings()
    return BotSettings(
        thinking=_thinking_from_document(bot_id, document.get(BotsConfigs.SETTINGS_THINKING_KEY)),
        skills=_texts_from_document(bot_id, document, BotsConfigs.SETTINGS_SKILLS_KEY),
        admin_users=_texts_from_document(bot_id, document, BotsConfigs.SETTINGS_ADMIN_USERS_KEY),
        app_id=_app_id_from_document(bot_id, document),
    )


def _row_to_config(row: Any) -> BotConfig:
    bot_id = str(row["id"])
    return BotConfig(
        bot_id=bot_id,
        bot_token=str(row["bot_token"]),
        signing_secret=str(row["signing_secret"]).encode(),
        settings=_settings_from_document(bot_id, row.get("settings")),
    )


def _summary(bot_id: str, active: bool, document: Any) -> BotSummary:
    settings = _settings_from_document(bot_id, document)
    return BotSummary(bot_id, active, settings.skills, settings.admin_users)


def list_summaries() -> list[BotSummary]:
    """Every bot, inactive ones included, without its secrets."""
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, active, settings FROM bots ORDER BY id")
        return [_summary(str(row["id"]), row["active"], row["settings"]) for row in cur.fetchall()]


def add_skills(bot_id: str, names: list[str]) -> frozenset[str] | None:
    """Append the names the bot's list doesn't hold yet and return the list, or None when there is no such bot.

    One statement, so a change made to the settings at the same time is kept.
    """
    key = BotsConfigs.SETTINGS_SKILLS_KEY
    current = f"COALESCE(settings -> '{key}', '[]'::jsonb)"
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            f"UPDATE bots SET settings = jsonb_set(settings, '{{{key}}}', {current} || "
            f"(SELECT COALESCE(jsonb_agg(name), '[]'::jsonb) FROM unnest(%(names)s::text[]) AS name WHERE NOT {current} ? name), true) "
            "WHERE id = %(bot_id)s RETURNING settings",
            {"names": names, "bot_id": bot_id},
        )
        row = cur.fetchone()
    return _settings_from_document(bot_id, row["settings"]).skills if row else None


class SupabaseBotRepository:
    def get_by_app_id(self, app_id: str) -> BotConfig | None:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(f"{BotsConfigs.SELECT_BOT} WHERE b.settings ->> '{BotsConfigs.SETTINGS_APP_ID_KEY}' = %s AND b.active = TRUE LIMIT 1", (app_id,))
            row = cur.fetchone()
            return _row_to_config(row) if row else None

    def get_by_id(self, bot_id: str) -> BotConfig:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(f"{BotsConfigs.SELECT_BOT} WHERE b.id = %s AND b.active = TRUE", (bot_id,))
            row = cur.fetchone()
            if not row:
                raise BotNotFoundError(f"No active bot found for id={bot_id!r}")
            return _row_to_config(row)

    def update_settings(self, bot_id: str, change: BotSettingsChange) -> BotSettings:
        key = BotsConfigs.SETTINGS_THINKING_KEY
        known = f"- '{BotsConfigs.SETTINGS_EMOJI_KEY}' - '{BotsConfigs.SETTINGS_ENABLED_KEY}'"
        rest = f"(COALESCE(settings -> '{key}', '{{}}'::jsonb) {known})"
        patch = {}
        if change.thinking.emoji is not None:
            patch[BotsConfigs.SETTINGS_EMOJI_KEY] = change.thinking.emoji
        if change.thinking.enabled is not None:
            patch[BotsConfigs.SETTINGS_ENABLED_KEY] = change.thinking.enabled

        # One statement, so a value that was not given is merged into the document as the database has it now (a concurrent change to it
        # is not undone), and a key this version does not know stays. A reset removes only the keys this version knows, and the object
        # too when nothing else is in it, so the bot follows the defaults. The keys are constants of BotsConfigs and the patch is a bound
        # parameter: nothing an admin types is part of the SQL text.
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"UPDATE bots SET settings = CASE "
                f"WHEN %(reset)s AND {rest} = '{{}}'::jsonb THEN settings - '{key}' "
                f"WHEN %(reset)s THEN jsonb_set(settings, '{{{key}}}', {rest}, true) "
                f"ELSE jsonb_set(settings, '{{{key}}}', COALESCE(settings -> '{key}', '{{}}'::jsonb) || %(patch)s, true) END "
                "WHERE id = %(bot_id)s AND active = TRUE RETURNING settings",
                {"reset": change.thinking.reset, "patch": Jsonb(patch), "bot_id": bot_id},
            )
            row = cur.fetchone()
            if not row:
                raise BotNotFoundError(f"No active bot found for id={bot_id!r}")
            return _settings_from_document(bot_id, row["settings"])
