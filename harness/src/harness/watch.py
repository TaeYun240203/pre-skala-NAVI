"""Watch for a state that should change but has not: an event with a place starts soon.

Every `watch_every_s` the clock lists users whose phone reported a location in the last
ACTIVE, reads their calendar through the backend MCP, and admits a `watch` trigger for each
timed event with a place that starts within LEAD: stage `early` once, then `soon` within SOON.
The turn decides with the location and route tools whether the user should leave now;
being on time is a silent turn. The (event, start, stage) source key admits each check once.
"""

import asyncio
import json
import logging
from contextlib import suppress
from datetime import datetime, timedelta

import asyncpg

from harness import store
from harness.adapters import aom
from harness.adapters.mcp import McpServer, McpUnavailable, ToolResult
from harness.domain import WatchTrigger, format_time, source_key
from harness.scheduler import Clock, Enqueue

log = logging.getLogger("harness.watch")

ACTIVE = timedelta(minutes=30)
LEAD = timedelta(minutes=60)
SOON = timedelta(minutes=25)


async def active_users(pool: asyncpg.Pool, now: datetime) -> list[str]:
    try:
        async with pool.acquire() as connection, connection.transaction(readonly=True):
            c = await aom.resolve(connection, "locations")
            rows = await connection.fetch(
                f"SELECT DISTINCT {c['user_id']}::text AS user_id FROM {aom.table_name('locations')} WHERE {c['at']} >= $1",
                now - ACTIVE,
            )
    except (LookupError, *aom.SHAPE_ERRORS) as error:
        log.warning("watch: AOM locations unavailable: %s", error)
        return []
    return [row["user_id"] for row in rows]


def events(result: ToolResult) -> list[dict]:
    data = result.data
    if data is None and result.text:
        with suppress(json.JSONDecodeError):
            data = json.loads(result.text)
    found = data.get("events") if isinstance(data, dict) else None
    return [event for event in found or [] if isinstance(event, dict)]


def due(event: dict, now: datetime) -> WatchTrigger | None:
    if event.get("all_day") or not event.get("location") or not isinstance(event.get("id"), str):
        return None
    try:
        start = datetime.fromisoformat(event["start"])
    except (KeyError, TypeError, ValueError):
        return None
    if start.tzinfo is None or not now < start <= now + LEAD:
        return None
    return WatchTrigger(
        type="watch", event_id=event["id"], title=str(event.get("title") or ""), start=start,
        place=str(event["location"]), stage="soon" if start - now <= SOON else "early", checked_at=now,
    )


async def check(pool: asyncpg.Pool, backend: McpServer, enqueue: Enqueue, now: datetime) -> list[tuple[str, str]]:
    admitted = []
    for user_id in await active_users(pool, now):
        try:
            async with backend.session(user_id) as session:
                result = await session.call_tool("calendar_list_events", {"days_ahead": 1, "limit": 20})
        except McpUnavailable as error:
            log.warning("watch: calendar unavailable for %s: %s", user_id, error)
            continue
        if result.is_error:
            continue
        for trigger in filter(None, (due(event, now) for event in events(result))):
            body = trigger.model_dump(mode="json") | {"start": format_time(trigger.start), "checked_at": format_time(now)}
            async with pool.acquire() as connection:
                trigger_id, duplicate = await store.admit_trigger(connection, user_id, "watch", source_key(trigger), body)
            if not duplicate:
                log.info("watch admitted user_id=%s event_id=%s stage=%s trigger_id=%s", user_id, trigger.event_id, trigger.stage, trigger_id)
                await enqueue(user_id, trigger_id)
                admitted.append((user_id, trigger_id))
    return admitted


class WatchClock:
    def __init__(self, pool: asyncpg.Pool, backend: McpServer, enqueue: Enqueue, *, clock: Clock, every_s: float) -> None:
        self._pool, self._backend, self._enqueue, self._clock, self.every_s = pool, backend, enqueue, clock, every_s
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="harness-watch-clock")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task

    async def _run(self) -> None:
        while True:
            try:
                await check(self._pool, self._backend, self._enqueue, self._clock())
            except Exception:
                log.exception("watch check failed")
            await asyncio.sleep(self.every_s)
