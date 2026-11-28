"""Schedule clock: firing through admission, catch-up, once-removal, the background task and app wiring."""

import asyncio
import json
import os
import sys
import types
from datetime import date, datetime, timedelta

import asyncpg
import httpx
import pytest

from harness import scheduler, store
from harness.adapters.mcp import McpServer
from harness.app import create_app, mcp_servers
from harness.config import Settings
from harness.domain import KST, TRIGGER_BODY, TurnContext, source_key
from harness.queue import UserQueues

URL = os.environ.get("HARNESS_TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5434/harness_test")
WAIT = 5
NOW = datetime(2026, 11, 28, 12, 41, 30, tzinfo=KST)  # Saturday
SETTINGS = Settings(database_url=URL, llm_provider="scripted", chat_mcp_url=None, backend_mcp_url=None)


async def add(pool: asyncpg.Pool, next_at: datetime, *, user_id: str = "u_1", repeat: str = "daily",
              title: str = "모닝콜", task: str = "깨우고 일정 알려주기", enabled: bool = True) -> str:
    async with pool.acquire() as connection:
        row = await store.create_schedule(connection, user_id, title, task, repeat, next_at)
        if not enabled:
            await store.update_schedule(connection, user_id, row["schedule_id"], enabled=False)
    return row["schedule_id"]


async def schedule_row(pool: asyncpg.Pool, schedule_id: str) -> asyncpg.Record | None:
    async with pool.acquire() as connection:
        return await connection.fetchrow("SELECT * FROM harness.schedules WHERE schedule_id=$1", schedule_id)


async def schedule_triggers(pool: asyncpg.Pool) -> list[asyncpg.Record]:
    async with pool.acquire() as connection:
        return await connection.fetch(
            "SELECT * FROM harness.triggers WHERE type='schedule' ORDER BY substring(trigger_id FROM 3)::bigint"
        )


class Enqueued:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.changed = asyncio.Event()

    async def __call__(self, user_id: str, trigger_id: str) -> None:
        self.calls.append((user_id, trigger_id))
        self.changed.set()

    async def wait_for(self, count: int) -> None:
        async def reached() -> None:
            while len(self.calls) < count:
                self.changed.clear()
                await self.changed.wait()
        await asyncio.wait_for(reached(), WAIT)


class Turns:
    """A run_turn that records contexts; `gate`, when set, holds each turn until released."""

    def __init__(self, gate: asyncio.Event | None = None) -> None:
        self.contexts: list[TurnContext] = []
        self.started = asyncio.Event()
        self.gate = gate

    async def __call__(self, ctx: TurnContext) -> str:
        self.contexts.append(ctx)
        self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        return "replied"


async def test_due_schedule_fires_once(pool: asyncpg.Pool) -> None:
    schedule_id = await add(pool, NOW - timedelta(minutes=1), repeat="once")
    later = await add(pool, NOW + timedelta(minutes=1), repeat="once")
    enqueued = Enqueued()
    fired = await scheduler.tick(pool, NOW, enqueue=enqueued)
    [trigger] = await schedule_triggers(pool)
    assert fired == [("u_1", trigger["trigger_id"])] and enqueued.calls == fired
    body = json.loads(trigger["body"])
    assert body == {
        "type": "schedule", "schedule_id": schedule_id, "fired_at": "2026-11-28T12:40:30.000+09:00",
        "title": "모닝콜", "task": "깨우고 일정 알려주기",
    }
    assert trigger["source_key"] == source_key(TRIGGER_BODY.validate_json(trigger["body"]))
    assert trigger["outcome"] is None and trigger["user_id"] == "u_1"
    row = await schedule_row(pool, schedule_id)
    assert row["last_fired_at"] == row["next_at"] == NOW - timedelta(minutes=1)
    assert (await schedule_row(pool, later))["last_fired_at"] is None


async def test_tick_twice_same_now_fires_once(pool: asyncpg.Pool) -> None:
    await add(pool, NOW - timedelta(minutes=1), repeat="once")
    await add(pool, NOW - timedelta(minutes=1), repeat="daily")
    enqueued = Enqueued()
    first = await scheduler.tick(pool, NOW, enqueue=enqueued)
    second = await scheduler.tick(pool, NOW, enqueue=enqueued)
    async with pool.acquire() as connection:
        counts = await connection.fetch(
            "SELECT body->>'schedule_id' AS schedule_id, count(*) FROM harness.triggers WHERE type='schedule' GROUP BY 1 ORDER BY 1"
        )
    for row in counts:
        print(f"schedule {row['schedule_id']}: count(*) = {row['count']}")
    assert len(first) == 2 and second == []
    assert [row["count"] for row in counts] == [1, 1]
    assert len(enqueued.calls) == 2


async def test_concurrent_ticks_fire_once(pool: asyncpg.Pool) -> None:
    for minutes in range(1, 6):
        await add(pool, NOW - timedelta(minutes=minutes), repeat="once")
    enqueued = Enqueued()
    results = await asyncio.gather(*(scheduler.tick(pool, NOW, enqueue=enqueued) for _ in range(4)))
    assert sum(len(result) for result in results) == 5
    assert len(await schedule_triggers(pool)) == 5


async def test_daily_missed_three_days_fires_once_and_moves_to_future(pool: asyncpg.Pool) -> None:
    missed = datetime(2026, 11, 25, 7, 0, tzinfo=KST)
    schedule_id = await add(pool, missed, repeat="daily")
    weekly = await add(pool, datetime(2026, 11, 7, 9, 0, tzinfo=KST), repeat="weekly")  # Saturday, 3 weeks ago
    enqueued = Enqueued()
    await scheduler.tick(pool, NOW, enqueue=enqueued)
    await scheduler.tick(pool, NOW + timedelta(seconds=1), enqueue=enqueued)
    triggers = await schedule_triggers(pool)
    assert [json.loads(t["body"])["fired_at"] for t in triggers] == [
        "2026-11-07T09:00:00.000+09:00", "2026-11-25T07:00:00.000+09:00",
    ]
    row = await schedule_row(pool, schedule_id)
    assert row["next_at"] == datetime(2026, 11, 29, 7, 0, tzinfo=KST) and row["last_fired_at"] == missed
    assert (await schedule_row(pool, weekly))["next_at"] == datetime(2026, 12, 5, 9, 0, tzinfo=KST)


async def test_disabled_is_not_fired(pool: asyncpg.Pool) -> None:
    schedule_id = await add(pool, NOW - timedelta(hours=1), enabled=False)
    enqueued = Enqueued()
    assert await scheduler.tick(pool, NOW, enqueue=enqueued) == []
    assert await schedule_triggers(pool) == [] and enqueued.calls == []
    row = await schedule_row(pool, schedule_id)
    assert row["next_at"] == NOW - timedelta(hours=1) and row["last_fired_at"] is None


async def test_fired_at_equals_scheduled_time(pool: asyncpg.Pool) -> None:
    at = datetime(2026, 11, 28, 7, 0, tzinfo=KST)
    schedule_id = await add(pool, at, repeat="weekdays")
    await scheduler.tick(pool, at + timedelta(seconds=5, microseconds=300_000), enqueue=Enqueued())
    [trigger] = await schedule_triggers(pool)
    assert json.loads(trigger["body"])["fired_at"] == "2026-11-28T07:00:00.000+09:00"
    assert trigger["source_key"] == f"{schedule_id}|2026-11-28T07:00:00.000+09:00"


async def test_external_post_of_same_firing_is_a_duplicate(pool: asyncpg.Pool) -> None:
    at = NOW - timedelta(minutes=1)
    schedule_id = await add(pool, at, repeat="once")
    external = {"type": "schedule", "schedule_id": schedule_id, "fired_at": "2026-11-28T03:40:30Z"}
    async with pool.acquire() as connection:
        first_id, _ = await store.admit_trigger(
            connection, "u_1", "schedule", source_key(TRIGGER_BODY.validate_json(json.dumps(external))), external,
        )
    fired = await scheduler.tick(pool, NOW, enqueue=Enqueued())
    assert fired == [("u_1", first_id)]
    assert len(await schedule_triggers(pool)) == 1


async def test_crash_between_trigger_insert_and_advance_changes_nothing(pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch) -> None:
    missed = NOW - timedelta(days=1)
    schedule_id = await add(pool, missed, repeat="daily")
    real_update = store.update_schedule

    async def lost(*args: object, **kwargs: object) -> None:
        raise ConnectionResetError("connection lost before next_at moved")
    monkeypatch.setattr(store, "update_schedule", lost)
    enqueued = Enqueued()
    with pytest.raises(ConnectionResetError):
        await scheduler.tick(pool, NOW, enqueue=enqueued)
    assert await schedule_triggers(pool) == [] and enqueued.calls == []
    row = await schedule_row(pool, schedule_id)
    assert (row["next_at"], row["last_fired_at"]) == (missed, None)
    monkeypatch.setattr(store, "update_schedule", real_update)
    assert len(await scheduler.tick(pool, NOW, enqueue=enqueued)) == 1
    assert len(await schedule_triggers(pool)) == 1


async def test_once_is_listed_until_run_ends_then_gone(pool: asyncpg.Pool) -> None:
    schedule_id = await add(pool, NOW - timedelta(seconds=1), repeat="once")
    daily = await add(pool, NOW - timedelta(seconds=1), repeat="daily", user_id="u_2")
    gate = asyncio.Event()
    turns = Turns(gate)
    queues = UserQueues(pool, turns, on_run_finished=scheduler.run_finished_hook(pool))
    try:
        await scheduler.tick(pool, NOW, enqueue=queues.enqueue)
        await asyncio.wait_for(turns.started.wait(), WAIT)
        async with pool.acquire() as connection:
            listed = [row["schedule_id"] for row in await store.list_schedules(connection, "u_1")]
        assert listed == [schedule_id]
        gate.set()
        await asyncio.wait_for(queues.drain(), WAIT)
    finally:
        await queues.close()
    assert await schedule_row(pool, schedule_id) is None
    assert await schedule_row(pool, daily) is not None
    assert [t["outcome"] for t in await schedule_triggers(pool)] == ["replied", "replied"]


async def test_once_is_removed_after_error_outcome(pool: asyncpg.Pool) -> None:
    schedule_id = await add(pool, NOW - timedelta(seconds=1), repeat="once")

    async def failing(ctx: TurnContext) -> str:
        raise RuntimeError("model down")
    queues = UserQueues(pool, failing, on_run_finished=scheduler.run_finished_hook(pool))
    try:
        await scheduler.tick(pool, NOW, enqueue=queues.enqueue)
        await asyncio.wait_for(queues.drain(), WAIT)
    finally:
        await queues.close()
    assert await schedule_row(pool, schedule_id) is None
    assert [t["outcome"] for t in await schedule_triggers(pool)] == ["error"]


async def test_delete_during_run_lets_run_finish(pool: asyncpg.Pool) -> None:
    schedule_id = await add(pool, NOW - timedelta(seconds=1), repeat="daily", title="뉴스", task="뉴스 요약")
    gate = asyncio.Event()
    turns = Turns(gate)
    queues = UserQueues(pool, scheduler.with_schedule_tasks(pool, turns), on_run_finished=scheduler.run_finished_hook(pool))
    try:
        await scheduler.tick(pool, NOW, enqueue=queues.enqueue)
        await asyncio.wait_for(turns.started.wait(), WAIT)
        async with pool.acquire() as connection:
            assert await store.delete_schedule(connection, "u_1", schedule_id)
        gate.set()
        await asyncio.wait_for(queues.drain(), WAIT)
    finally:
        await queues.close()
    [ctx] = turns.contexts
    assert ctx.triggers[0].model_extra == {"title": "뉴스", "task": "뉴스 요약"}
    assert [t["outcome"] for t in await schedule_triggers(pool)] == ["replied"]


async def admit_external(pool: asyncpg.Pool, body: dict, user_id: str = "u_1") -> str:
    async with pool.acquire() as connection:
        trigger_id, _ = await store.admit_trigger(
            connection, user_id, "schedule", source_key(TRIGGER_BODY.validate_json(json.dumps(body))), body,
        )
    return trigger_id


async def test_external_trigger_without_task_loads_it_from_the_row(pool: asyncpg.Pool) -> None:
    schedule_id = await add(pool, NOW + timedelta(days=1), title="물", task="물 마시라고 하기")
    turns = Turns()
    queues = UserQueues(pool, scheduler.with_schedule_tasks(pool, turns))
    try:
        trigger_id = await admit_external(pool, {"type": "schedule", "schedule_id": schedule_id, "fired_at": "2026-11-28T12:00:00.000+09:00"})
        await queues.enqueue("u_1", trigger_id)
        await asyncio.wait_for(queues.drain(), WAIT)
    finally:
        await queues.close()
    [ctx] = turns.contexts
    assert ctx.triggers[0].model_extra == {"title": "물", "task": "물 마시라고 하기"}
    assert ctx.triggers[0].schedule_id == schedule_id


async def test_external_trigger_without_task_and_row_is_error(pool: asyncpg.Pool) -> None:
    other_users = await add(pool, NOW + timedelta(days=1), user_id="u_2")
    turns = Turns()
    queues = UserQueues(pool, scheduler.with_schedule_tasks(pool, turns))
    try:
        ids = [
            await admit_external(pool, {"type": "schedule", "schedule_id": schedule_id, "fired_at": "2026-11-28T12:00:00.000+09:00"})
            for schedule_id in ("s_999", other_users)
        ]
        for trigger_id in ids:
            await queues.enqueue("u_1", trigger_id)
        await asyncio.wait_for(queues.drain(), WAIT)
    finally:
        await queues.close()
    assert turns.contexts == []
    async with pool.acquire() as connection:
        rows = await connection.fetch(
            "SELECT t.outcome, r.error FROM harness.triggers t JOIN harness.runs r USING (run_id) ORDER BY t.trigger_id"
        )
    assert [row["outcome"] for row in rows] == ["error", "error"]
    assert all(row["error"].startswith("ScheduleNotFound") for row in rows)


async def test_sweep_removes_once_rows_whose_run_already_ended(pool: asyncpg.Pool) -> None:
    # A process died after finish_run but before the once row was deleted.
    done = await add(pool, NOW - timedelta(minutes=2), repeat="once")
    running = await add(pool, NOW - timedelta(minutes=1), repeat="once")
    await scheduler.tick(pool, NOW, enqueue=Enqueued())
    first, _ = await schedule_triggers(pool)
    async with pool.acquire() as connection:
        run_id = await store.open_run(connection, "u_1", [first["trigger_id"]])
        await store.finish_run(connection, "u_1", run_id, "silent")
    assert await scheduler.sweep_finished_once(pool) == 1
    assert await schedule_row(pool, done) is None
    assert await schedule_row(pool, running) is not None


async def test_clock_task_fires_overdue_on_start_and_new_rows_on_wake(pool: asyncpg.Pool) -> None:
    await add(pool, NOW - timedelta(days=2), repeat="daily")
    enqueued = Enqueued()
    clock = scheduler.ScheduleClock(pool, enqueued, clock=lambda: NOW)
    clock.start()
    try:
        await enqueued.wait_for(1)
        await add(pool, NOW - timedelta(seconds=1), repeat="once")
        clock.wake()
        await enqueued.wait_for(2)
    finally:
        await clock.stop()
    assert len(await schedule_triggers(pool)) == 2
    assert clock.stopped


async def test_clock_waits_until_earliest_next_at(pool: asyncpg.Pool) -> None:
    clock = scheduler.ScheduleClock(pool, Enqueued(), clock=lambda: NOW, max_wait_s=60.0)
    assert await clock.seconds_until_next(NOW) == 60.0
    await add(pool, NOW + timedelta(seconds=5), enabled=False)
    assert await clock.seconds_until_next(NOW) == 60.0
    await add(pool, NOW + timedelta(seconds=30))
    assert await clock.seconds_until_next(NOW) == 30.0
    await add(pool, NOW + timedelta(hours=3))
    assert await clock.seconds_until_next(NOW) == 30.0
    fired_once = await add(pool, NOW - timedelta(seconds=5), repeat="once")
    async with pool.acquire() as connection:
        await store.update_schedule(connection, "u_1", fired_once, last_fired_at=NOW - timedelta(seconds=5))
    assert await clock.seconds_until_next(NOW) == 30.0  # an already-fired once row waits for its run, not the clock


async def test_clock_does_not_fire_on_a_skipped_date(pool: asyncpg.Pool) -> None:
    monday = datetime(2026, 11, 30, 7, 30, tzinfo=KST)
    schedule_id = await add(pool, monday, repeat="weekdays")
    async with pool.acquire() as connection:
        await store.update_schedule(connection, "u_1", schedule_id, skip_dates=[date(2026, 12, 1)])
    enqueued = Enqueued()
    assert len(await scheduler.tick(pool, monday + timedelta(seconds=1), enqueue=enqueued)) == 1
    wednesday = datetime(2026, 12, 2, 7, 30, tzinfo=KST)
    assert (await schedule_row(pool, schedule_id))["next_at"] == wednesday  # Tuesday is passed over
    assert await scheduler.tick(pool, datetime(2026, 12, 1, 23, 59, tzinfo=KST), enqueue=enqueued) == []
    assert len(await scheduler.tick(pool, wednesday, enqueue=enqueued)) == 1
    assert [json.loads(t["body"])["fired_at"][:10] for t in await schedule_triggers(pool)] == ["2026-11-30", "2026-12-02"]
    assert (await schedule_row(pool, schedule_id))["next_at"] == datetime(2026, 12, 3, 7, 30, tzinfo=KST)


async def test_schedule_tool_wakes_clock_after_its_transaction(pool: asyncpg.Pool) -> None:
    later = NOW + timedelta(minutes=5)
    enqueued = Enqueued()
    clock = scheduler.ScheduleClock(pool, enqueued, clock=lambda: later)
    registry = scheduler.WakingRegistry(pool=pool, wake=clock.wake)
    scheduler.register(registry, pool=pool, settings=SETTINGS, clock=lambda: NOW)
    async with pool.acquire() as connection:
        trigger_id, _ = await store.admit_trigger(connection, "u_1", "chat", "1", {
            "type": "chat", "message_id": 1, "text": "1분 뒤 알려줘", "at": "2026-11-28T12:41:00.000+09:00",
        })
        run_id = await store.open_run(connection, "u_1", [trigger_id])
    ctx = TurnContext(user_id="u_1", run_id=run_id, anchor_trigger_id=trigger_id, trigger_ids=(trigger_id,), triggers=(
        TRIGGER_BODY.validate_json(json.dumps({"type": "chat", "message_id": 1, "text": "x", "at": "2026-11-28T12:41:00.000+09:00"})),
    ))
    clock.start()
    try:
        assert await clock.seconds_until_next(later) == clock.max_wait_s
        result = await registry.copy().dispatch(ctx, "schedule_create", {
            "title": "알림", "task": "알려주기", "at": "2026-11-28T12:42:30.000+09:00", "repeat": "once",
        })
        assert not result.is_error, result.text
        await enqueued.wait_for(1)
    finally:
        await clock.stop()
    [trigger] = await schedule_triggers(pool)
    assert json.loads(trigger["body"])["schedule_id"] == result.data["schedule_id"]


async def test_app_shutdown_mid_run_then_restart_finishes_once_and_removes_it(pool: asyncpg.Pool) -> None:
    schedule_id = await add(pool, NOW - timedelta(hours=2), repeat="once", title="약", task="약 먹으라고 하기")
    blocked = Turns(asyncio.Event())
    app = create_app(SETTINGS, run_turn=blocked, clock=lambda: NOW)
    async with app.router.lifespan_context(app):
        assert app.state.clock() == NOW and callable(app.state.wake_scheduler)
        await asyncio.wait_for(blocked.started.wait(), WAIT)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            unauthenticated = await client.get("/harness/v1/schedules")
    assert unauthenticated.status_code == 401 and unauthenticated.json()["service"] == "harness"
    [trigger] = await schedule_triggers(pool)
    assert trigger["outcome"] is None and trigger["run_id"] is not None
    assert (await schedule_row(pool, schedule_id))["last_fired_at"] == NOW - timedelta(hours=2)
    # Restart: the open run is replayed, the overdue once schedule is not fired again.
    turns = Turns()
    app = create_app(SETTINGS, run_turn=turns, clock=lambda: NOW + timedelta(minutes=1))
    async with app.router.lifespan_context(app):
        await asyncio.wait_for(turns.started.wait(), WAIT)
        await asyncio.wait_for(app.state.queues.drain(), WAIT)
    [again] = await schedule_triggers(pool)
    assert (again["trigger_id"], again["outcome"]) == (trigger["trigger_id"], "replied")
    assert [ctx.triggers[0].model_extra["task"] for ctx in blocked.contexts + turns.contexts] == ["약 먹으라고 하기"] * 2
    assert await schedule_row(pool, schedule_id) is None
    async with pool.acquire() as connection:
        assert await connection.fetchval("SELECT count(*) FROM harness.runs") == 1


async def test_app_wake_scheduler_fires_new_due_rows(pool: asyncpg.Pool) -> None:
    turns = Turns()
    app = create_app(SETTINGS, run_turn=turns, clock=lambda: NOW)
    async with app.router.lifespan_context(app):
        await add(pool, NOW - timedelta(seconds=1), repeat="once")
        app.state.wake_scheduler()
        await asyncio.wait_for(turns.started.wait(), WAIT)
        await asyncio.wait_for(app.state.queues.drain(), WAIT)
    assert [t["outcome"] for t in await schedule_triggers(pool)] == ["replied"]
    async with pool.acquire() as connection:
        assert await connection.fetchval("SELECT count(*) FROM harness.schedules") == 0


def test_mcp_servers_appends_optional_servers(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(database_url=URL, llm_provider="scripted", chat_mcp_url="http://c/chat/mcp", backend_mcp_url="http://b/mcp", internal_token="t")
    module = types.ModuleType("harness.optional_servers")
    module.optional_servers = lambda given: [McpServer("vault", "http://v/mcp")] if given is settings else []
    monkeypatch.setitem(sys.modules, "harness.optional_servers", module)
    assert [server.name for server in mcp_servers(settings)] == ["chat", "backend", "vault"]
    monkeypatch.setitem(sys.modules, "harness.optional_servers", None)
    assert [server.name for server in mcp_servers(settings)] == ["chat", "backend"]
