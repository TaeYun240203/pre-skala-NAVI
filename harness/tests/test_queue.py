"""Per-user queue: FIFO per user, concurrency across users, chat batching, run bookkeeping."""

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable

import asyncpg
import httpx
import pytest_asyncio

from harness import store
from harness.app import create_app, run_turn_silent
from harness.config import Settings
from harness.domain import TurnContext
from harness.queue import UserQueues

URL = os.environ.get(
    "HARNESS_TEST_DATABASE_URL",
    "postgresql://postgres:postgres@localhost:5434/harness_test",
)
WAIT = 5


def chat(n: int) -> tuple[str, str, dict]:
    return "chat", str(n), {"type": "chat", "message_id": n, "text": f"m{n}", "at": "2026-11-28T12:00:00.000+09:00"}


def aom(n: int) -> tuple[str, str, dict]:
    event_id = f"e_{n}"
    return "aom", event_id, {
        "type": "aom", "event_id": event_id, "kind": "event",
        "when": {"start": "2026-11-28T12:00:00.000+09:00", "end": "2026-11-28T12:00:10.000+09:00"},
        "context": {"n": n},
    }


async def admit(pool: asyncpg.Pool, user_id: str, trigger: tuple[str, str, dict]) -> str:
    async with pool.acquire() as connection:
        trigger_id, _ = await store.admit_trigger(connection, user_id, *trigger)
    return trigger_id


async def outcomes(pool: asyncpg.Pool, trigger_ids: list[str]) -> list[str | None]:
    async with pool.acquire() as connection:
        rows = await connection.fetch(
            "SELECT trigger_id, outcome FROM harness.triggers WHERE trigger_id = ANY($1::text[])", trigger_ids
        )
    by_id = {row["trigger_id"]: row["outcome"] for row in rows}
    return [by_id[trigger_id] for trigger_id in trigger_ids]


class Turns:
    def __init__(self) -> None:
        self.contexts: list[TurnContext] = []
        self.started: dict[int, asyncio.Event] = {}
        self.plan: dict[int, Callable[[TurnContext], Awaitable[str]]] = {}

    def started_event(self, index: int) -> asyncio.Event:
        return self.started.setdefault(index, asyncio.Event())

    async def __call__(self, ctx: TurnContext) -> str:
        index = len(self.contexts)
        self.contexts.append(ctx)
        self.started_event(index).set()
        behavior = self.plan.get(index)
        return "replied" if behavior is None else await behavior(ctx)

    def batches(self) -> list[tuple[str, ...]]:
        return [ctx.trigger_ids for ctx in self.contexts]


def blocked_until(gate: asyncio.Event, outcome: str = "replied") -> Callable[[TurnContext], Awaitable[str]]:
    async def behavior(ctx: TurnContext) -> str:
        await gate.wait()
        return outcome
    return behavior


@pytest_asyncio.fixture
async def turns() -> Turns:
    return Turns()


@pytest_asyncio.fixture
async def finished() -> list[tuple[str, str, tuple[str, ...], str]]:
    return []


@pytest_asyncio.fixture
async def queues(pool, turns, finished) -> AsyncIterator[UserQueues]:
    async def on_run_finished(user_id: str, run_id: str, trigger_ids: tuple[str, ...], outcome: str) -> None:
        finished.append((user_id, run_id, tuple(trigger_ids), outcome))

    user_queues = UserQueues(pool, turns, on_run_finished=on_run_finished)
    yield user_queues
    await user_queues.close()


async def test_fifo_per_user(pool, queues, turns) -> None:
    ids = [await admit(pool, "u_1", aom(n)) for n in range(3)]
    gate = asyncio.Event()
    turns.plan[0] = blocked_until(gate)
    await queues.enqueue("u_1", ids[0])
    await asyncio.wait_for(turns.started_event(0).wait(), WAIT)
    await queues.enqueue("u_1", ids[1])
    await queues.enqueue("u_1", ids[2])
    gate.set()
    await asyncio.wait_for(queues.drain("u_1"), WAIT)
    assert turns.batches() == [(ids[0],), (ids[1],), (ids[2],)]
    assert await outcomes(pool, ids) == ["replied"] * 3


async def test_users_run_concurrently(pool, queues, turns) -> None:
    first = await admit(pool, "u_1", aom(1))
    second = await admit(pool, "u_2", aom(1))
    other_started = asyncio.Event()

    async def wait_for_other(ctx: TurnContext) -> str:
        # Only completes if u_2's turn starts while u_1's turn is still running.
        await other_started.wait()
        return "silent"

    async def mark_started(ctx: TurnContext) -> str:
        other_started.set()
        return "replied"

    turns.plan[0] = wait_for_other
    turns.plan[1] = mark_started
    await queues.enqueue("u_1", first)
    await asyncio.wait_for(turns.started_event(0).wait(), WAIT)
    await queues.enqueue("u_2", second)
    await asyncio.wait_for(queues.drain(), WAIT)
    assert await outcomes(pool, [first, second]) == ["silent", "replied"]


async def test_consecutive_chat_triggers_are_bundled(pool, queues, turns, finished) -> None:
    head = await admit(pool, "u_1", chat(1))
    rest = [await admit(pool, "u_1", chat(n)) for n in (2, 3, 4)]
    gate = asyncio.Event()
    turns.plan[0] = blocked_until(gate)
    await queues.enqueue("u_1", head)
    await asyncio.wait_for(turns.started_event(0).wait(), WAIT)
    for trigger_id in rest:
        await queues.enqueue("u_1", trigger_id)
    gate.set()
    await asyncio.wait_for(queues.drain("u_1"), WAIT)
    assert turns.batches() == [(head,), tuple(rest)]
    bundled = turns.contexts[1]
    assert bundled.anchor_trigger_id == rest[0]
    assert [trigger.message_id for trigger in bundled.triggers] == [2, 3, 4]
    assert await outcomes(pool, rest) == ["replied"] * 3
    async with pool.acquire() as connection:
        run = await connection.fetchrow("SELECT * FROM harness.runs WHERE run_id=$1", bundled.run_id)
    assert tuple(run["trigger_ids"]) == tuple(rest)
    assert finished[1] == ("u_1", bundled.run_id, tuple(rest), "replied")


async def test_aom_trigger_is_not_bundled_with_chat(pool, queues, turns) -> None:
    head = await admit(pool, "u_1", chat(1))
    c2 = await admit(pool, "u_1", chat(2))
    a1 = await admit(pool, "u_1", aom(1))
    c3 = await admit(pool, "u_1", chat(3))
    c4 = await admit(pool, "u_1", chat(4))
    gate = asyncio.Event()
    turns.plan[0] = blocked_until(gate)
    await queues.enqueue("u_1", head)
    await asyncio.wait_for(turns.started_event(0).wait(), WAIT)
    for trigger_id in (c2, a1, c3, c4):
        await queues.enqueue("u_1", trigger_id)
    gate.set()
    await asyncio.wait_for(queues.drain("u_1"), WAIT)
    assert turns.batches() == [(head,), (c2,), (a1,), (c3, c4)]


async def test_run_row_exists_before_turn_starts(pool, turns) -> None:
    # A one-connection pool: the turn can only acquire it if the worker released it.
    async with asyncpg.create_pool(URL, min_size=1, max_size=1, timeout=5, command_timeout=5) as tiny:
        seen: list[tuple] = []

        async def inspect(ctx: TurnContext) -> str:
            async with tiny.acquire(timeout=WAIT) as connection:
                run = await connection.fetchrow(
                    "SELECT trigger_ids, ended_at FROM harness.runs WHERE user_id=$1 AND run_id=$2",
                    ctx.user_id, ctx.run_id,
                )
                trigger = await connection.fetchrow(
                    "SELECT run_id, outcome FROM harness.triggers WHERE trigger_id=$1", ctx.anchor_trigger_id
                )
            seen.append((tuple(run["trigger_ids"]), run["ended_at"], trigger["run_id"], trigger["outcome"]))
            return "silent"

        turns.plan[0] = inspect
        user_queues = UserQueues(tiny, turns)
        try:
            trigger_id = await admit(pool, "u_1", chat(1))
            await user_queues.enqueue("u_1", trigger_id)
            await asyncio.wait_for(user_queues.drain("u_1"), WAIT)
        finally:
            await user_queues.close()
    run_id = turns.contexts[0].run_id
    assert seen == [((trigger_id,), None, run_id, None)]
    assert await outcomes(pool, [trigger_id]) == ["silent"]


async def test_exception_sets_error_and_worker_continues(pool, queues, turns, finished) -> None:
    failing = await admit(pool, "u_1", aom(1))
    following = await admit(pool, "u_1", aom(2))

    async def boom(ctx: TurnContext) -> str:
        raise RuntimeError("boom in turn")

    turns.plan[0] = boom
    await queues.enqueue("u_1", failing)
    await queues.enqueue("u_1", following)
    await asyncio.wait_for(queues.drain("u_1"), WAIT)
    result = await outcomes(pool, [failing, following])
    print("outcomes from harness.triggers:", *result)
    assert result == ["error", "replied"]
    async with pool.acquire() as connection:
        error = await connection.fetchval(
            "SELECT error FROM harness.runs WHERE run_id=$1", turns.contexts[0].run_id
        )
        ok_error = await connection.fetchval(
            "SELECT error FROM harness.runs WHERE run_id=$1", turns.contexts[1].run_id
        )
    assert "boom in turn" in error
    assert ok_error is None
    assert [entry[3] for entry in finished] == ["error", "replied"]


async def test_cancelled_turn_is_error_and_worker_continues(pool, queues, turns) -> None:
    cancelled = await admit(pool, "u_1", aom(1))
    following = await admit(pool, "u_1", aom(2))

    async def cancel_inside(ctx: TurnContext) -> str:
        inner = asyncio.ensure_future(asyncio.Event().wait())
        inner.cancel()
        await inner  # raises CancelledError although the worker itself is not cancelled
        return "replied"

    turns.plan[0] = cancel_inside
    await queues.enqueue("u_1", cancelled)
    await queues.enqueue("u_1", following)
    await asyncio.wait_for(queues.drain("u_1"), WAIT)
    assert await outcomes(pool, [cancelled, following]) == ["error", "replied"]


async def test_enqueue_same_trigger_twice_runs_once(pool, queues, turns) -> None:
    blocker = await admit(pool, "u_1", aom(1))
    twice = await admit(pool, "u_1", aom(2))
    gate = asyncio.Event()
    turns.plan[0] = blocked_until(gate)
    await queues.enqueue("u_1", blocker)
    await asyncio.wait_for(turns.started_event(0).wait(), WAIT)
    await queues.enqueue("u_1", blocker)
    await queues.enqueue("u_1", twice)
    await queues.enqueue("u_1", twice)
    gate.set()
    await asyncio.wait_for(queues.drain("u_1"), WAIT)
    assert turns.batches() == [(blocker,), (twice,)]


async def test_enqueue_of_finished_trigger_is_noop(pool, queues, turns, finished) -> None:
    trigger_id = await admit(pool, "u_1", chat(1))
    async with pool.acquire() as connection:
        run_id = await store.open_run(connection, "u_1", [trigger_id])
        await store.finish_run(connection, "u_1", run_id, "replied")
    await queues.enqueue("u_1", trigger_id)
    await asyncio.wait_for(queues.drain("u_1"), WAIT)
    assert turns.contexts == []
    assert finished == []


async def test_close_during_turn_leaves_run_open(pool, turns, finished) -> None:
    trigger_id = await admit(pool, "u_1", chat(1))
    turns.plan[0] = blocked_until(asyncio.Event())
    user_queues = UserQueues(pool, turns)
    await user_queues.enqueue("u_1", trigger_id)
    await asyncio.wait_for(turns.started_event(0).wait(), WAIT)
    await asyncio.wait_for(user_queues.close(), WAIT)
    async with pool.acquire() as connection:
        run = await connection.fetchrow(
            "SELECT ended_at, error FROM harness.runs WHERE run_id=$1", turns.contexts[0].run_id
        )
        trigger = await connection.fetchrow("SELECT run_id, outcome FROM harness.triggers WHERE trigger_id=$1", trigger_id)
    assert (run["ended_at"], run["error"]) == (None, None)
    assert (trigger["run_id"], trigger["outcome"]) == (turns.contexts[0].run_id, None)


async def test_enqueue_run_reruns_open_run_with_same_id(pool, queues, turns, finished) -> None:
    ids = [await admit(pool, "u_1", chat(n)) for n in (1, 2)]
    async with pool.acquire() as connection:
        run_id = await store.open_run(connection, "u_1", ids)
    await queues.enqueue_run("u_1", run_id, ids)
    await queues.enqueue("u_1", ids[1])  # a re-sent member must not start a second run
    await asyncio.wait_for(queues.drain("u_1"), WAIT)
    assert [(ctx.run_id, ctx.trigger_ids, ctx.anchor_trigger_id) for ctx in turns.contexts] == [
        (run_id, tuple(ids), ids[0])
    ]
    assert await outcomes(pool, ids) == ["replied", "replied"]
    assert finished == [("u_1", run_id, tuple(ids), "replied")]
    async with pool.acquire() as connection:
        assert await connection.fetchval("SELECT count(*) FROM harness.runs") == 1


async def test_app_wires_queue_into_trigger_route(pool) -> None:
    app = create_app(Settings(database_url=URL, llm_provider="scripted", internal_token="t"), run_turn=run_turn_silent)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                "/harness/v1/triggers", headers={"X-User-Id": "u_1", "X-Internal-Token": "t"},
                json={"type": "chat", "message_id": 1, "text": "hi", "at": "2026-11-28T12:00:00.000+09:00"},
            )
        assert response.status_code == 202
        await asyncio.wait_for(app.state.queues.drain("u_1"), WAIT)
        assert await outcomes(pool, [response.json()["trigger_id"]]) == ["silent"]
