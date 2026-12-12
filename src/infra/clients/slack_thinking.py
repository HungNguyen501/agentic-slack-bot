"""The thinking placeholder's messages in Slack."""
from slack_sdk.errors import SlackApiError

from domain.bots.configs import BotsConfigs
from domain.bots.errors import MessageRateLimitedError
from infra.clients import slack


class SlackThinkingMessages:
    def post(self, channel: str, thread_ts: str, text: str, token: str) -> str:
        return slack.post_message(channel, text, thread_ts, token=token)

    def update(self, channel: str, ts: str, text: str, token: str) -> None:
        try:
            slack.update_message(channel, ts, text, token=token)
        except SlackApiError as exc:
            if exc.response is not None and exc.response.status_code == 429:
                raise MessageRateLimitedError(float(exc.response.headers.get("Retry-After", BotsConfigs.DEFAULT_RETRY_AFTER_SECONDS))) from exc
            raise
