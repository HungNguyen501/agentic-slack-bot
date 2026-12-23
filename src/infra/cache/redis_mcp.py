"""The tool list of each MCP connection, cached in Redis so a question does not list the tools again. It holds no credential."""
import json
import logging
from dataclasses import asdict

import redis

from domain.mcp.configs import McpConfigs
from domain.mcp.models import McpTool
from infra.cache.redis_client import client as redis_client

log = logging.getLogger("mcp.cache")


def get_tools(connection_name: str) -> list[McpTool] | None:
    try:
        raw = redis_client.get(f"mcp_tools:{connection_name}")
        return [McpTool(**t) for t in json.loads(raw)] if raw else None
    except (redis.RedisError, ValueError, TypeError):
        log.warning("Could not read the cached tools of %s", connection_name, exc_info=True)
        return None


def set_tools(connection_name: str, tools: list[McpTool]) -> None:
    try:
        redis_client.set(f"mcp_tools:{connection_name}", json.dumps([asdict(t) for t in tools]), ex=McpConfigs.TOOLS_CACHE_TTL_SECONDS)
    except redis.RedisError:
        log.warning("Could not cache the tools of %s", connection_name, exc_info=True)
