"""Schedule rules and the model's in-process schedule tools (C §4, §6)."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from functools import partial
from typing import Any

import asyncpg

from harness import store
from harness.adapters.mcp import ToolResult
from harness.domain import KST, format_time
from harness.tools import ToolRegistry, ToolSpec, TurnContextLike

REPEATS = ("once", "daily", "weekdays", "weekly")
TITLE_MAX = 20
Clock = Callable[[], datetime]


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
        "task": {"type": "string", "minLength": 1, "description": "What mr.skala should do when the schedule fires."},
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
        ToolSpec("schedule_create", "Create a schedule; at the time mr.skala runs `task`.", CREATE_SCHEMA,
                 partial(schedule_create, **bound), journal=True),
        ToolSpec("schedule_list", "List this user's schedules, nearest next run first.", LIST_SCHEMA,
                 partial(schedule_list, **bound)),
        ToolSpec("schedule_cancel", "Delete one of this user's schedules.", CANCEL_SCHEMA,
                 partial(schedule_cancel, **bound), journal=True),
    ])
