import logging
from functools import partial

import pytest
from psycopg.types.json import Jsonb
from tests.support.db import fake_connect as shared_fake_connect

from domain.bots.configs import BotsConfigs
from domain.bots.errors import BotNotFoundError
from domain.bots.models import BotSettings, BotSettingsChange, ThinkingAnimation, ThinkingChange
from domain.bots.skills import BotSummary
from infra.db.bots import SupabaseBotRepository, add_skills, list_summaries

repo = SupabaseBotRepository()

ROW = {
    "id": "b1",
    "bot_token": "xoxb-1",
    "signing_secret": "sig",
    "settings": {"thinking": {"emoji": ":eyes:", "enabled": False}, "skills": ["jobs", "metadata"], "admin_users": ["U1"], "app_id": "A1"},
}


fake_connect = partial(shared_fake_connect, "infra.db.bots.connect")


def test_get_by_app_id_only_finds_active_bots_and_maps_the_row():
    with fake_connect(fetchone=ROW) as cur:
        bot = repo.get_by_app_id("A1")

    sql, params = cur.execute.call_args.args
    assert "b.settings ->> 'app_id' = %s AND b.active = TRUE" in sql and params == ("A1",)
    assert (bot.bot_id, bot.bot_token, bot.signing_secret) == ("b1", "xoxb-1", b"sig")
    assert (bot.settings.skills, bot.settings.admin_users, bot.settings.app_id) == (frozenset({"jobs", "metadata"}), frozenset({"U1"}), "A1")


def test_get_by_app_id_returns_none_for_an_unknown_app():
    with fake_connect(fetchone=None):
        assert repo.get_by_app_id("nope") is None


def test_get_by_id_raises_a_core_error_for_an_unknown_or_inactive_bot():
    with fake_connect(fetchone=None), pytest.raises(BotNotFoundError, match="b9"):
        repo.get_by_id("b9")


def test_the_settings_document_is_part_of_the_bot():
    with fake_connect(fetchone=ROW):
        bot = repo.get_by_id("b1")

    assert bot.settings == BotSettings(ThinkingAnimation(":eyes:", False), frozenset({"jobs", "metadata"}), frozenset({"U1"}), "A1")


@pytest.mark.parametrize("document", [{}, {"thinking": {}}, {"other": {"x": 1}}], ids=["empty", "empty-thinking", "unknown-key-only"])
def test_a_bot_nobody_configured_has_the_defaults(document):
    with fake_connect(fetchone={**ROW, "settings": document}):
        bot = repo.get_by_id("b1")

    assert bot.settings == BotSettings()
    assert bot.settings.thinking == ThinkingAnimation(BotsConfigs.DEFAULT_THINKING_EMOJI, True)


def test_a_key_that_is_missing_is_the_default_and_the_other_key_is_kept():
    with fake_connect(fetchone={**ROW, "settings": {"thinking": {"enabled": False}}}):
        bot = repo.get_by_id("b1")

    assert bot.settings.thinking == ThinkingAnimation(BotsConfigs.DEFAULT_THINKING_EMOJI, False)


@pytest.mark.parametrize(
    "document, expected, key",
    [
        ({"thinking": {"emoji": "🙏", "enabled": False}}, ThinkingAnimation(BotsConfigs.DEFAULT_THINKING_EMOJI, False), "emoji"),
        ({"thinking": {"emoji": 5}}, ThinkingAnimation(), "emoji"),
        ({"thinking": {"emoji": ":eyes:", "enabled": "no"}}, ThinkingAnimation(":eyes:", True), "enabled"),
        ({"thinking": [1]}, ThinkingAnimation(), "thinking"),
        ([1], ThinkingAnimation(), "settings"),
    ],
    ids=["unicode-emoji", "emoji-not-text", "enabled-not-bool", "thinking-not-object", "document-not-object"],
)
def test_a_value_the_code_cannot_use_is_the_default_and_is_logged_not_raised(caplog, document, expected, key):
    with fake_connect(fetchone={**ROW, "settings": document}), caplog.at_level(logging.WARNING, logger="bots.infra"):
        bot = repo.get_by_id("b1")

    assert bot.settings.thinking == expected
    assert "Bot b1" in caplog.text and key in caplog.text


def test_update_settings_merges_only_the_given_keys_in_one_statement_for_the_active_bot():
    with fake_connect(fetchone={"settings": {"thinking": {"emoji": ":hourglass:", "enabled": False}}}) as cur:
        result = repo.update_settings("b1", BotSettingsChange(ThinkingChange(emoji=":hourglass:")))

    sql, params = cur.execute.call_args.args
    assert "jsonb_set(settings, '{thinking}', COALESCE(settings -> 'thinking', '{}'::jsonb) || %(patch)s, true)" in sql
    assert "WHERE id = %(bot_id)s AND active = TRUE RETURNING settings" in sql
    assert params["reset"] is False and params["bot_id"] == "b1"
    assert isinstance(params["patch"], Jsonb) and params["patch"].obj == {"emoji": ":hourglass:"}
    assert result == BotSettings(ThinkingAnimation(":hourglass:", False))
    assert cur.execute.call_count == 1


def test_update_settings_sends_both_keys_when_both_are_given():
    with fake_connect(fetchone={"settings": {"thinking": {"emoji": ":eyes:", "enabled": True}}}) as cur:
        repo.update_settings("b1", BotSettingsChange(ThinkingChange(emoji=":eyes:", enabled=True)))

    assert cur.execute.call_args.args[1]["patch"].obj == {"emoji": ":eyes:", "enabled": True}


def test_a_reset_removes_only_the_known_keys_and_returns_the_defaults():
    with fake_connect(fetchone={"settings": {"other": {"x": 1}}}) as cur:
        result = repo.update_settings("b1", BotSettingsChange(ThinkingChange(reset=True)))

    sql, params = cur.execute.call_args.args
    assert "- 'emoji' - 'enabled'" in sql and "THEN settings - 'thinking'" in sql and params["reset"] is True
    assert result == BotSettings()


def test_update_settings_raises_a_core_error_when_no_active_bot_matches():
    with fake_connect(fetchone=None), pytest.raises(BotNotFoundError, match="b9"):
        repo.update_settings("b9", BotSettingsChange(ThinkingChange(emoji=":eyes:", enabled=True)))


def test_an_empty_skills_list_is_kept_as_empty_and_is_not_a_problem(caplog):
    with fake_connect(fetchone={**ROW, "settings": {"skills": []}}), caplog.at_level(logging.WARNING, logger="bots.infra"):
        bot = repo.get_by_id("b1")

    assert bot.settings.skills == frozenset()
    assert caplog.text == ""


@pytest.mark.parametrize("key", ["skills", "admin_users"])
@pytest.mark.parametrize("value", ["ALL", 5, None, {"a": 1}, ["jobs", 3], [["jobs"]]], ids=["text", "number", "null", "object", "mixed-list", "nested-list"])
def test_a_list_setting_that_is_not_a_list_of_texts_is_empty_and_is_logged_not_raised(caplog, key, value):
    with fake_connect(fetchone={**ROW, "settings": {key: value}}), caplog.at_level(logging.WARNING, logger="bots.infra"):
        bot = repo.get_by_id("b1")

    assert getattr(bot.settings, key) == frozenset()
    assert "Bot b1" in caplog.text and f"settings.{key}" in caplog.text


@pytest.mark.parametrize("value", ["", 5, None, ["A1"]], ids=["empty", "number", "null", "list"])
def test_an_app_id_that_is_not_a_non_empty_text_is_no_app_and_is_logged_not_raised(caplog, value):
    with fake_connect(fetchone={**ROW, "settings": {"app_id": value}}), caplog.at_level(logging.WARNING, logger="bots.infra"):
        bot = repo.get_by_id("b1")

    assert bot.settings.app_id is None
    assert "Bot b1" in caplog.text and "settings.app_id" in caplog.text


def test_one_unreadable_value_does_not_spoil_the_others():
    with fake_connect(fetchone={**ROW, "settings": {"skills": "ALL", "admin_users": ["U1"], "app_id": "A1", "thinking": {"emoji": ":eyes:"}}}):
        bot = repo.get_by_id("b1")

    assert bot.settings == BotSettings(ThinkingAnimation(":eyes:", True), frozenset(), frozenset({"U1"}), "A1")


def test_a_thinking_update_returns_the_other_settings_as_the_database_has_them():
    stored = {"thinking": {"emoji": ":hourglass:"}, "skills": ["jobs"], "admin_users": ["U1"], "app_id": "A1"}
    with fake_connect(fetchone={"settings": stored}):
        result = repo.update_settings("b1", BotSettingsChange(ThinkingChange(emoji=":hourglass:")))

    assert result == BotSettings(ThinkingAnimation(":hourglass:", True), frozenset({"jobs"}), frozenset({"U1"}), "A1")


@pytest.mark.parametrize("change", [ThinkingChange(emoji=":eyes:"), ThinkingChange(enabled=False), ThinkingChange(reset=True)], ids=["emoji", "enabled", "reset"])
def test_a_thinking_update_never_names_the_skills_admins_or_app_keys_in_its_statement(change):
    with fake_connect(fetchone={"settings": {}}) as cur:
        repo.update_settings("b1", BotSettingsChange(change))

    sql = cur.execute.call_args.args[0]
    assert "'skills'" not in sql and "'admin_users'" not in sql and "'app_id'" not in sql


def test_the_summaries_cover_every_bot_and_read_no_secret():
    rows = [
        {"id": "a", "active": True, "settings": {"skills": ["jobs"], "admin_users": ["U1"]}},
        {"id": "b", "active": False, "settings": {}},
    ]
    with fake_connect(fetchall=rows) as cur:
        assert list_summaries() == [BotSummary("a", True, frozenset({"jobs"}), frozenset({"U1"})), BotSummary("b", False, frozenset(), frozenset())]

    (sql,) = cur.execute.call_args.args
    assert "vault" not in sql and "WHERE" not in sql


def test_adding_skills_appends_in_one_statement_and_returns_the_list():
    with fake_connect(fetchone={"settings": {"skills": ["jobs", "linear"]}}) as cur:
        assert add_skills("a", ["linear"]) == frozenset({"jobs", "linear"})

    sql, params = cur.execute.call_args.args
    assert "jsonb_set(settings, '{skills}'" in sql and "unnest(%(names)s::text[])" in sql and "RETURNING settings" in sql
    assert params == {"names": ["linear"], "bot_id": "a"}


def test_adding_skills_to_an_unknown_bot_returns_none():
    with fake_connect(fetchone=None):
        assert add_skills("nope", ["linear"]) is None
