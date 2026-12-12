"""Composition root of the worker service: the one place that builds adapters and the use cases that run on them."""
import functools

from domain.characters.configs import CharactersConfigs
from api.dispatch import ToolServices
from domain.pr_reminders.message import VOICE_SPEC as PR_REMINDER_VOICE_SPEC
from domain.bots.ports import BotRepository
from service.bots.settings import BotSettingsService
from service.bots.thinking import ThinkingService
from infra.clients.slack_thinking import SlackThinkingMessages
from infra.db.bots import SupabaseBotRepository
from service.channel_analysis.service import ChannelAnalysisService
from infra.clients.openai_extraction import OpenAIExtractionModel
from infra.clients.slack_files import SlackChannelFiles
from infra.clients.slack_history import SlackChannelHistory
from service.characters import CharacterService
from infra.files.character_files_source import FilesCharacterSource
from infra.db.known_skills import SupabaseKnownSkills
from infra.cache.redis_thread_characters import RedisThreadCharacterStore
from infra.db.characters import SupabaseCharacterRepository
from shared.configs import AgentConfigs, Configs
from infra.cache.redis_client import client as redis_client
from service.dataset_sync import DatasetSyncService
from infra.clients.databricks_fetcher import DatabricksDatasetFetcher
from infra.clients.slack_notifier import SlackFailureNotifier
from infra.db.datasets import SupabaseDatasetRepository
from domain.schedules.ports import ScheduleRepository
from infra.db.schedules import SupabaseScheduleRepository


@functools.cache
def bot_repository() -> BotRepository:
    return SupabaseBotRepository()


@functools.cache
def bot_settings_service() -> BotSettingsService:
    return BotSettingsService(bot_repository())


@functools.cache
def thinking_service() -> ThinkingService:
    # One per process: the service holds the throttle that every animating conversation of the process shares.
    return ThinkingService(SlackThinkingMessages())


@functools.cache
def schedule_repository() -> ScheduleRepository:
    return SupabaseScheduleRepository()


@functools.cache
def dataset_sync_service() -> DatasetSyncService:
    return DatasetSyncService(SupabaseDatasetRepository(), DatabricksDatasetFetcher(), schedule_repository(), SlackFailureNotifier())


@functools.cache
def character_service() -> CharacterService:
    return CharacterService(
        SupabaseCharacterRepository(),
        RedisThreadCharacterStore(redis_client, AgentConfigs.THREAD_CHARACTER_TTL_SECONDS),
        SupabaseKnownSkills(),
        FilesCharacterSource(),
        {CharactersConfigs.FEATURE_PR_REMINDER: PR_REMINDER_VOICE_SPEC},
    )


@functools.cache
def channel_analysis_service() -> ChannelAnalysisService:
    # The service keeps a little per-run state (the files of a message an analysis call deferred), which is only safe because
    # `rq worker` forks a process per job; run in-process it would carry that state from one job to the next.
    return ChannelAnalysisService(SlackChannelHistory(), SlackChannelFiles(), OpenAIExtractionModel(Configs.EXTRACTION_MODEL))


@functools.cache
def tool_services() -> ToolServices:
    return ToolServices(
        schedules=schedule_repository(),
        dataset_sync=dataset_sync_service(),
        characters=character_service(),
        channel_analysis=channel_analysis_service(),
        bot_settings=bot_settings_service(),
    )
