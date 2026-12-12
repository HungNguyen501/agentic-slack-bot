"""Shared Redis client."""
from redis import Redis

from shared.configs import Configs

client = Redis.from_url(Configs.REDIS_URL)
