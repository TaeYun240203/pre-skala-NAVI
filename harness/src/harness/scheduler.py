"""Schedule rules, the model's in-process schedule tools and the schedule clock (C §3.5, §3.6, §4, §6)."""

import asyncio
import dataclasses
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta
from functools import partial
from typing import Any

import asyncpg

from harness import store
from harness.adapters.mcp import ToolResult
from harness.domain import KST, ScheduleTrigger, TurnContext, format_time, source_key
from harness.tools import ToolRegistry, ToolSpec, TurnContextLike

log = logging.getLogger("harness.scheduler")

REPEATS = ("once", "daily", "weekdays", "weekly")
TITLE_MAX = 20
WAKING_TOOLS = frozenset({"schedule_create", "schedule_cancel"})
Clock = Callable[[], datetime]
Enqueue = Callable[[str, str], Awaitable[None]]
RunTurn = Callable[[TurnContext], Awaitable[str]]


def _fits(repeat: str, base: datetime, candidate: datetime) -> bool:
    if repeat == "weekdays":
        return candidate.weekday() < 5
    if repeat == "weekly":
        return candidate.weekday() == base.weekday()
    return True


def next_occurrence(repeat: str, base: datetime, now: datetime) -> datetime | None:
    """First firing strictly after both `base` and `now`, at `base`'s wall time in +09:00; None for once."""
    if repeat not in REPEATS:
        raise ValueError(f"unknown repeat {repeat!r}")
    if repeat == "once":
        return None
    base, now = base.astimezone(KST), now.astimezone(KST)
    after = max(base, now)
    candidate = datetime.combine(after.date(), base.timetz())
    while candidate <= after or not _fits(repeat, base, candidate):
        candidate += timedelta(days=1)
    return candidate


def first_occurrence(repeat: str, at: datetime) -> datetime:
    """`at` itself when it fits the rule (a weekdays schedule set on a weekend starts Monday)."""
    at = at.astimezone(KST)
    if repeat == "once" or _fits(repeat, at, at):
        return at
    return next_occurrence(repeat, at, at)


def schedule_item(row: asyncpg.Record) -> dict:
    """One entry of the C §4 list (also the PATCH response shape)."""
    return {
        "schedule_id": row["schedule_id"], "title": row["title"], "repeat": row["repeat"],
        "next_at": format_time(row["next_at"]), "enabled": row["enabled"], "created_at": format_time(row["created_at"]),
    }


def _bad(reason: str) -> ToolResult:
    return ToolResult(is_error=True, text=f"bad_argument: {reason}")


def _text(args: dict, name: str) -> str | None:
    value = args.get(name)
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        return None
    return value


def _anchor_message_id(ctx: TurnContextLike) -> int | None:
    for trigger_id, trigger in zip(ctx.trigger_ids, ctx.triggers):
        if trigger_id == ctx.anchor_trigger_id and getattr(trigger, "type", None) == "chat":
            return trigger.message_id
    return None


@asynccontextmanager
async def _connection(pool: asyncpg.Pool, conn: Any) -> AsyncIterator[Any]:
    if conn is not None:
        yield conn
        return
    async with pool.acquire() as acquired:
        yield acquired


async def schedule_create(ctx: TurnContextLike, args: dict, *, conn: Any = None, pool: asyncpg.Pool, clock: Clock) -> ToolResult:
    title, task = _text(args, "title"), _text(args, "task")
    if title is None or len(title) > TITLE_MAX:
        return _bad(f"title must be 1-{TITLE_MAX} characters.")
    if task is None:
        return _bad("task must be a non-empty string.")
    repeat = args.get("repeat")
    if repeat not in REPEATS:
        return _bad(f"repeat must be one of {', '.join(REPEATS)}.")
    raw_at = args.get("at")
    try:
        at = datetime.fromisoformat(raw_at) if isinstance(raw_at, str) else None
    except ValueError:
        at = None
    if at is None or at.tzinfo is None:
        return _bad("at must be an ISO 8601 time with an offset, e.g. 2026-11-29T07:00:00.000+09:00.")
    now = clock()
    if at <= now:
        return ToolResult(is_error=True, text=f"bad_time: at {format_time(at)} is not after the current time {format_time(now)}.")
    try:
        next_at = first_occurrence(repeat, at)
    except OverflowError:
        return _bad("at is out of range.")
    async with _connection(pool, conn) as connection:
        row = await store.create_schedule(
            connection, ctx.user_id, title, task, repeat, next_at, created_from=_anchor_message_id(ctx),
        )
    return ToolResult(data=schedule_item(row))


BRIEFINGS = (
    ("아침 브리핑", "아침 브리핑: 오늘 일정과 오늘까지 할 일을 알려 줘.", 7, 30),
    ("저녁 정리", "저녁 정리: 오늘 정해진 일과 내일 할 일을 알려 줘.", 22, 0),
)


async def seed_briefings(connection: asyncpg.Connection, user_id: str, now: datetime) -> bool:
    """Once per user: add the two daily briefing schedules (the user may turn them off). True when added."""
    if await connection.fetchval(
        "INSERT INTO harness.briefing_seeds (user_id) VALUES ($1) ON CONFLICT DO NOTHING RETURNING user_id", user_id,
    ) is None:
        return False
    local = now.astimezone(KST)
    for title, task, hour, minute in BRIEFINGS:
        at = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        await store.create_schedule(connection, user_id, title, task, "daily", at if at > local else at + timedelta(days=1))
    log.info("briefing schedules seeded user_id=%s", user_id)
    return True


async def schedule_list(ctx: TurnContextLike, args: dict, *, conn: Any = None, pool: asyncpg.Pool, clock: Clock) -> ToolResult:
    async with _connection(pool, conn) as connection:
        rows = await store.list_schedules(connection, ctx.user_id)
    return ToolResult(data={"schedules": [schedule_item(row) for row in rows]})


async def schedule_cancel(ctx: TurnContextLike, args: dict, *, conn: Any = None, pool: asyncpg.Pool, clock: Clock) -> ToolResult:
    schedule_id = _text(args, "schedule_id")
    if schedule_id is None:
        return _bad("schedule_id must be a non-empty string.")
    async with _connection(pool, conn) as connection:
        deleted = await store.delete_schedule(connection, ctx.user_id, schedule_id)
    if not deleted:
        return ToolResult(is_error=True, text=f"not_found: No schedule {schedule_id!r}.")
    return ToolResult(data={"schedule_id": schedule_id, "cancelled": True})


CREATE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "minLength": 1, "maxLength": TITLE_MAX, "description": "Short name shown in the app's schedule list."},
        "task": {"type": "string", "minLength": 1, "description": "What NAVI should do when the schedule fires."},
        "at": {"type": "string", "description": "First run time, ISO 8601 with offset, e.g. 2026-11-29T07:00:00.000+09:00."},
        "repeat": {"type": "string", "enum": list(REPEATS), "description": "Repeat rule, counted in +09:00."},
    },
    "required": ["title", "task", "at", "repeat"],
}
LIST_SCHEMA = {"type": "object", "properties": {}}
CANCEL_SCHEMA = {
    "type": "object",
    "properties": {"schedule_id": {"type": "string", "description": "Id from schedule_list, e.g. s_12."}},
    "required": ["schedule_id"],
}


def register(registry: ToolRegistry, *, pool: asyncpg.Pool, settings: Any, clock: Clock) -> None:
    bound = {"pool": pool, "clock": clock}
    registry.extend([
        ToolSpec("schedule_create", "Create a schedule; at the time NAVI runs `task`.", CREATE_SCHEMA,
                 partial(schedule_create, **bound), journal=True),
        ToolSpec("schedule_list", "List this user's schedules, nearest next run first.", LIST_SCHEMA,
                 partial(schedule_list, **bound)),
        ToolSpec("schedule_cancel", "Delete one of this user's schedules.", CANCEL_SCHEMA,
                 partial(schedule_cancel, **bound), journal=True),
    ])


@dataclasses.dataclass
class WakingRegistry(ToolRegistry):
    """ToolRegistry whose schedule tools wake the clock once `dispatch` returns.

    `dispatch` returns after `invoke` has committed the journal transaction, so the woken
    clock reads the new or deleted row (C §4: create/cancel wake the clock).
    """

    wake: Callable[[], None] | None = None

    def copy(self) -> "WakingRegistry":
        base = super().copy()
        fields = {field.name: getattr(base, field.name) for field in dataclasses.fields(base) if field.init}
        return WakingRegistry(**fields, wake=self.wake)

    async def dispatch(self, ctx: TurnContextLike, name: str, args: object) -> ToolResult:
        result = await super().dispatch(ctx, name, args)
        if name in WAKING_TOOLS and not result.is_error and self.wake is not None:
            self.wake()
        return result


DUE = """SELECT * FROM harness.schedules WHERE enabled AND next_at <= $1 AND last_fired_at IS DISTINCT FROM next_at
         ORDER BY next_at, substring(schedule_id FROM 3)::bigint FOR UPDATE SKIP LOCKED"""
EARLIEST = "SELECT min(next_at) FROM harness.schedules WHERE enabled AND last_fired_at IS DISTINCT FROM next_at"
REMOVE_ONCE = """DELETE FROM harness.schedules s USING harness.triggers t
   WHERE t.user_id=$1 AND t.trigger_id=ANY($2::text[]) AND t.type='schedule'
   AND s.user_id=t.user_id AND s.schedule_id=t.body->>'schedule_id' AND s.repeat='once' RETURNING s.schedule_id"""
SWEEP_ONCE = """DELETE FROM harness.schedules s WHERE s.repeat='once' AND EXISTS (
   SELECT 1 FROM harness.triggers t WHERE t.user_id=s.user_id AND t.type='schedule'
   AND t.body->>'schedule_id'=s.schedule_id AND t.outcome IS NOT NULL) RETURNING s.schedule_id"""


async def fire_due(pool: asyncpg.Pool, now: datetime) -> list[tuple[str, str]]:
    """One transaction: admit a trigger per due row and move the row past this firing.

    A row fires for `next_at` (the scheduled time, not `now`); a repeating row moves to its
    first occurrence after `now`, so missed days fire once. A once row keeps `next_at` and
    is marked by `last_fired_at = next_at` until its run ends. Returns (user_id, trigger_id).
    """
    fired = []
    async with pool.acquire() as connection, connection.transaction():
        for row in await connection.fetch(DUE, now):
            user_id, schedule_id, at = row["user_id"], row["schedule_id"], row["next_at"]
            trigger = ScheduleTrigger(type="schedule", schedule_id=schedule_id, fired_at=at, title=row["title"], task=row["task"])
            body = {"type": "schedule", "schedule_id": schedule_id, "fired_at": format_time(at), "title": row["title"], "task": row["task"]}
            trigger_id, duplicate = await store.admit_trigger(connection, user_id, "schedule", source_key(trigger), body)
            await store.update_schedule(
                connection, user_id, schedule_id, next_at=next_occurrence(row["repeat"], at, now), last_fired_at=at,
            )
            log.info("schedule fired user_id=%s schedule_id=%s fired_at=%s trigger_id=%s duplicate=%s",
                     user_id, schedule_id, format_time(at), trigger_id, duplicate)
            fired.append((user_id, trigger_id))
    return fired


async def tick(pool: asyncpg.Pool, now: datetime, *, enqueue: Enqueue) -> list[tuple[str, str]]:
    """Fire every due schedule (committed), then enqueue the triggers."""
    fired = await fire_due(pool, now)
    for user_id, trigger_id in fired:
        await enqueue(user_id, trigger_id)
    return fired


async def remove_finished_once(pool: asyncpg.Pool, user_id: str, run_id: str, trigger_ids: Sequence[str], outcome: str) -> None:
    """`UserQueues(on_run_finished=...)`: a run over a once schedule's trigger ended (any outcome)."""
    async with pool.acquire() as connection:
        removed = await connection.fetch(REMOVE_ONCE, user_id, list(trigger_ids))
    for row in removed:
        log.info("once schedule removed user_id=%s schedule_id=%s run_id=%s outcome=%s", user_id, row["schedule_id"], run_id, outcome)


def run_finished_hook(pool: asyncpg.Pool) -> Callable[[str, str, tuple[str, ...], str], Awaitable[None]]:
    return partial(remove_finished_once, pool)


async def sweep_finished_once(pool: asyncpg.Pool) -> int:
    """Startup: remove once rows whose run ended in a process that died before removing them."""
    async with pool.acquire() as connection:
        removed = await connection.fetch(SWEEP_ONCE)
    if removed:
        log.info("startup removed %d once schedules whose run had ended", len(removed))
    return len(removed)


class ScheduleNotFound(LookupError):
    """A schedule trigger without its own `task` names a schedule this user does not have."""


def with_schedule_tasks(pool: asyncpg.Pool, run_turn: RunTurn) -> RunTurn:
    """Give externally posted schedule triggers without `task` the row's title and task.

    Clock-fired triggers carry their own snapshot and run even after the row is deleted.
    """
    async def run(ctx: TurnContext) -> str:
        missing = [
            index for index, body in enumerate(ctx.triggers)
            if isinstance(body, ScheduleTrigger) and not isinstance((body.model_extra or {}).get("task"), str)
        ]
        if not missing:
            return await run_turn(ctx)
        triggers = list(ctx.triggers)
        async with pool.acquire() as connection:
            for index in missing:
                row = await store.get_schedule(connection, ctx.user_id, triggers[index].schedule_id)
                if row is None:
                    raise ScheduleNotFound(f"trigger {ctx.trigger_ids[index]} names schedule {triggers[index].schedule_id!r}, which does not exist")
                triggers[index] = triggers[index].model_copy(update={"title": row["title"], "task": row["task"]})
        return await run_turn(ctx.model_copy(update={"triggers": tuple(triggers)}))
    return run


class ScheduleClock:
    """Background task: tick at start (after recovery), then sleep until the earliest `next_at` or a wake."""

    def __init__(self, pool: asyncpg.Pool, enqueue: Enqueue, *, clock: Clock,
                 max_wait_s: float = 60.0, retry_s: float = 1.0, error_wait_s: float = 5.0) -> None:
        self._pool = pool
        self._enqueue = enqueue
        self._clock = clock
        self.max_wait_s = max_wait_s
        self._retry_s = retry_s
        self._error_wait_s = error_wait_s
        self._wakeup = asyncio.Event()
        self._task: asyncio.Task | None = None

    @property
    def stopped(self) -> bool:
        return self._task is None or self._task.done()

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="harness-schedule-clock")

    def wake(self) -> None:
        self._wakeup.set()

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task

    async def tick(self, now: datetime | None = None) -> list[tuple[str, str]]:
        return await tick(self._pool, self._clock() if now is None else now, enqueue=self._enqueue)

    async def seconds_until_next(self, now: datetime) -> float:
        """Seconds to the earliest unfired enabled `next_at`, capped; a due row skipped as locked retries soon."""
        async with self._pool.acquire() as connection:
            earliest = await connection.fetchval(EARLIEST)
        if earliest is None:
            return self.max_wait_s
        seconds = (earliest - now).total_seconds()
        return self._retry_s if seconds <= 0 else min(seconds, self.max_wait_s)

    async def _run(self) -> None:
        swept = False
        while True:
            self._wakeup.clear()
            try:
                if not swept:
                    await sweep_finished_once(self._pool)
                    swept = True
                await self.tick()
                timeout = await self.seconds_until_next(self._clock())
            except Exception:
                log.exception("schedule clock tick failed; retrying in %.0fs", self._error_wait_s)
                timeout = self._error_wait_s
            with suppress(TimeoutError):
                await asyncio.wait_for(self._wakeup.wait(), timeout)
