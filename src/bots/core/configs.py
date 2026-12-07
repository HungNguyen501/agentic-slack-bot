import re


class BotsConfigs:
    """The bot registry's query and the rules of a bot's thinking animation."""

    # Secrets live in Supabase Vault (see V7 migration); inner joins mean a bot whose secret id
    # no longer resolves is treated as not found rather than half-configured.
    SELECT_BOT = """
        SELECT b.id, b.enabled_skills, b.admin_users, b.app_id, b.thinking_emoji, b.thinking_enabled,
               token.decrypted_secret AS bot_token,
               signing.decrypted_secret AS signing_secret
        FROM bots b
        JOIN vault.decrypted_secrets token ON token.id = b.bot_token_secret_id
        JOIN vault.decrypted_secrets signing ON signing.id = b.signing_secret_secret_id
    """

    # The placeholder a bot posts while the agent works. V18 uses the same value as the column default, so keep the two in step.
    DEFAULT_THINKING_EMOJI = ":pepe-pray:"
    # A Slack emoji shortcode. A unicode emoji is refused: a shortcode is what an admin can read back from the settings. The cap is far
    # above any real emoji name; it keeps the placeholder, which gains one emoji a second for up to a job's 600 s, under Slack's
    # 40,000-character message limit. V18 has the same check on the column.
    THINKING_EMOJI_RE = re.compile(r"^:[a-z0-9_+'-]{1,40}:$")

    EMOJI_REFUSED = "`{emoji}` is not a Slack emoji shortcode. Give the name of a Slack emoji, such as `:hourglass_flowing_sand:` or `:eyes:`."
    NOTHING_TO_CHANGE = "Nothing to change: give an emoji, `enabled` true or false, or `reset`."
    RESET_WITH_CHANGES = "`reset` restores the defaults on its own; it can't be combined with an emoji or `enabled`."
