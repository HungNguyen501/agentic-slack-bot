"""Opening the data access request form: check eligibility, snapshot the form's dropdown options, post the "Open Form" button."""
import logging
import secrets
import time

from domain.access_control.access_request_button import build_form_blocks, build_form_button_value
from domain.access_control.access_request_options import FormOptionsError, build_form_options, options_redis_key
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import AccessControlRequestError
from domain.bots.models import BotConfig
from domain.dataset_sync.errors import DatasetNotSyncedError
from domain.dataset_sync.ports import DatasetReader
from infra.cache.redis_client import client as redis_client
from infra.clients import slack
from infra.db.access_request_categories import channel_authorized, get_access_request_category
from shared.configs import AgentConfigs

log = logging.getLogger("service.access_control.request_form")


class DataAccessFormService:
    """Posts the form button for a data access request once the channel is eligible; the form options come from the synced datasets."""

    def __init__(self, datasets: DatasetReader) -> None:
        self._datasets = datasets

    def stash_form_options(self) -> str:
        """Snapshot the form's synced dropdown options into Redis for the button about to be posted, and return the token naming it.

        The receiver must open the form within seconds of the click and may not read Supabase, so the worker reads the synced
        datasets here and the receiver only does a Redis GET. The snapshot lives as long as the button does.

        Raises:
            DatasetNotSyncedError: a dataset the form needs has no successful sync yet.
            FormOptionsError: the synced data can't make a working form.
        """
        options = build_form_options(
            self._datasets.get_rows(AccessControlConfigs.LOCATIONS_DATASET), self._datasets.get_rows(AccessControlConfigs.TAGS_DATASET)
        )
        token = secrets.token_urlsafe(16)
        redis_client.set(options_redis_key(token), options.to_json(), ex=AgentConfigs.ACCESS_REQUEST_BUTTON_TTL_SECONDS)
        return token

    def open_form(self, bot: BotConfig, request_type: str, channel: str, thread_ts: str, user_id: str | None) -> None:
        """Check eligibility for a data access request and, if allowed, post an interactive form button into the thread.

        Args:
            bot: Per-bot config carrying bot_id (for the eligibility lookup) and bot_token (to post to Slack).
            request_type: The kind of request; must be configured for this bot.
            channel: Slack channel ID the request was made in — must be whitelisted for this request_type.
            thread_ts: Thread timestamp to post the form button into.
            user_id: Slack user ID of the requester, carried through to the form submission.

        Raises:
            AccessControlRequestError: the request type isn't configured or isn't allowed in this channel, the form can't be
                prepared, or the button couldn't be posted; the message is the reply for the requester.
        """
        try:
            category = get_access_request_category(bot.bot_id, request_type)
        except Exception as exc:
            log.exception("Access request category lookup failed")
            raise AccessControlRequestError(f"Error checking access-request eligibility: {exc}") from exc

        if not channel_authorized(category, channel):
            raise AccessControlRequestError(
                "Sorry, data access requests of this type aren't available in this channel. Please reach out to your data team directly."
            )

        try:
            options_token = self.stash_form_options()
        except (DatasetNotSyncedError, FormOptionsError) as exc:
            log.warning("Form options unavailable: %s", exc)
            raise AccessControlRequestError(
                f"The request form can't be opened right now: {exc} "
                "An admin can fix this by syncing the datasets it reads (ask the bot to sync them). Please try again afterwards."
            ) from exc
        except Exception as exc:
            log.exception("Failed to prepare the data access request form")
            raise AccessControlRequestError(f"Error preparing the data access request form: {exc}") from exc

        button_value = build_form_button_value(request_type, channel, thread_ts, user_id, category.reviewers, options_token, int(time.time()))
        try:
            slack.post_message(channel, AccessControlConfigs.ACCESS_REQUEST_POSTED_MESSAGE, thread_ts, blocks=build_form_blocks(button_value), token=bot.bot_token)
        except Exception as exc:
            log.exception("Failed to post data access request button")
            raise AccessControlRequestError(f"Error opening the data access request form: {exc}") from exc
