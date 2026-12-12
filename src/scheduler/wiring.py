"""Composition root of the scheduler service."""
import functools

from domain.schedules.ports import ScheduleRepository
from infra.db.schedules import SupabaseScheduleRepository


@functools.cache
def schedule_repository() -> ScheduleRepository:
    return SupabaseScheduleRepository()
