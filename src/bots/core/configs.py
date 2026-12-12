import re


class BotsConfigs:
    """The bot registry's query, the shape of a bot's settings document and the rules of its thinking animation."""

    # Secrets live in Supabase Vault (see V7 migration); inner joins mean a bot whose secret id
    # no longer resolves is treated as not found rather than half-configured.
    SELECT_BOT = """
        SELECT b.id, b.settings,
               token.decrypted_secret AS bot_token,
               signing.decrypted_secret AS signing_secret
        FROM bots b
        JOIN vault.decrypted_secrets token ON token.id = b.bot_token_secret_id
        JOIN vault.decrypted_secrets signing ON signing.id = b.signing_secret_secret_id
    """

    # The keys of the `bots.settings` document (RFC-008): one object per feature. A key that is absent means the default, so a setting's
    # default is written only in this class. A key this version does not know is ignored on read and kept on write.
    SETTINGS_THINKING_KEY = "thinking"
    SETTINGS_EMOJI_KEY = "emoji"
    SETTINGS_ENABLED_KEY = "enabled"
    # Single values with no feature object around them (RFC-009): the skills the router may pick from for this bot (a list of names), the
    # Slack users who may manage it, and the Slack app that reaches it.
    SETTINGS_SKILLS_KEY = "skills"
    SETTINGS_ADMIN_USERS_KEY = "admin_users"
    SETTINGS_APP_ID_KEY = "app_id"

    # The placeholder a bot posts while the agent works, for a bot that never changed it.
    DEFAULT_THINKING_EMOJI = ":pepe-pray:"
    # A Slack emoji shortcode. A unicode emoji is refused: a shortcode is what an admin can read back from the settings. The cap is far
    # above any real emoji name; it keeps the placeholder, which gains one emoji a second for up to a job's 600 s, under Slack's
    # 40,000-character message limit. V19 has the same check on `settings`: keep them in step.
    THINKING_EMOJI_RE = re.compile(r"^:[a-z0-9_+'-]{1,40}:$")

    # One frame is added every interval. It is bounded by Slack's `chat.update` rate limit, which every conversation of the workspace shares, so
    # it is not configurable.
    THINKING_INTERVAL_SECONDS = 1.0
    # Every animating conversation of a worker process shares one budget of this gap between two `chat.update` calls, so N conversations
    # animating at once do not make N uncoordinated update loops. Per process only (each worker replica has its own budget); fine at this
    # app's scale, move to a Redis-backed limiter if that stops holding.
    MIN_GLOBAL_UPDATE_GAP_SECONDS = 1.0
    # How long to back off when Slack refuses an update as rate-limited without saying for how long.
    DEFAULT_RETRY_AFTER_SECONDS = 1.0

    EMOJI_REFUSED = "`{emoji}` is not a Slack emoji shortcode. Give the name of a Slack emoji, such as `:hourglass_flowing_sand:` or `:eyes:`."
    NOTHING_TO_CHANGE = "Nothing to change: give an emoji, `enabled` true or false, or `reset`."
    RESET_WITH_CHANGES = "`reset` restores the defaults on its own; it can't be combined with an emoji or `enabled`."
