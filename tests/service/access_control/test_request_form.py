from unittest.mock import patch

import pytest

from domain.access_control.access_request_options import FormOptions
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import AccessControlRequestError
from domain.bots.models import BotConfig
from domain.dataset_sync.errors import DatasetNotSyncedError
from infra.db.access_request_categories import AccessRequestCategory
from service.access_control.request_form import DataAccessFormService
from shared.configs import AgentConfigs

BOT = BotConfig(bot_id="bot-a", bot_token="xoxb-test", signing_secret=b"secret")
LOCATIONS = [{"company_key": "eaze_com", "company": "Eaze", "location_market": "CA", "location": "Eaze"}]
TAGS = [{"tag_name": "transaction"}]
CATEGORY = AccessRequestCategory(id="c1", bot_id="bot-a", request_type="r", channel_ids=["C1"], reviewers=["U2"])


class FakeDatasets:
    def __init__(self, rows=None, error=None):
        self._rows = rows or {AccessControlConfigs.LOCATIONS_DATASET: LOCATIONS, AccessControlConfigs.TAGS_DATASET: TAGS}
        self._error = error

    def get_rows(self, dataset):
        if self._error:
            raise self._error
        return self._rows[dataset]


def test_stash_form_options_writes_the_snapshot_to_redis_for_the_button_lifetime():
    with patch("service.access_control.request_form.redis_client", autospec=True) as redis_client:
        token = DataAccessFormService(FakeDatasets()).stash_form_options()

    key, payload = redis_client.set.call_args.args
    assert key == f"access_form_options:{token}"
    assert FormOptions.from_json(payload).tags == ["transaction"]
    assert redis_client.set.call_args.kwargs == {"ex": AgentConfigs.ACCESS_REQUEST_BUTTON_TTL_SECONDS}


def test_open_form_refuses_without_posting_when_a_dataset_was_never_synced():
    form = DataAccessFormService(FakeDatasets(error=DatasetNotSyncedError("Dataset 'store_locations' has not been synced yet.")))
    with (
        patch("service.access_control.request_form.get_access_request_category", autospec=True, return_value=CATEGORY),
        patch("service.access_control.request_form.slack.post_message", autospec=True) as post,
        pytest.raises(AccessControlRequestError, match="has not been synced yet"),
    ):
        form.open_form(BOT, "r", "C1", "1.0", "U1")

    post.assert_not_called()


def test_open_form_refuses_a_channel_the_request_type_is_not_allowed_in():
    with (
        patch("service.access_control.request_form.get_access_request_category", autospec=True, return_value=CATEGORY),
        patch("service.access_control.request_form.slack.post_message", autospec=True) as post,
        pytest.raises(AccessControlRequestError, match="aren't available in this channel"),
    ):
        DataAccessFormService(FakeDatasets()).open_form(BOT, "r", "C-OTHER", "1.0", "U1")

    post.assert_not_called()


def test_open_form_posts_the_button_into_the_thread_with_the_snapshot_token():
    with (
        patch("service.access_control.request_form.get_access_request_category", autospec=True, return_value=CATEGORY),
        patch("service.access_control.request_form.redis_client", autospec=True),
        patch("service.access_control.request_form.slack.post_message", autospec=True) as post,
    ):
        DataAccessFormService(FakeDatasets()).open_form(BOT, "r", "C1", "1.0", "U1")

    assert post.call_args.args[:3] == ("C1", AccessControlConfigs.ACCESS_REQUEST_POSTED_MESSAGE, "1.0")
    assert post.call_args.kwargs["token"] == "xoxb-test"
    assert post.call_args.kwargs["blocks"][1]["elements"][0]["action_id"] == "open_access_request_form"
