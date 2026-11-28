import asyncio
import json
import os
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio

import harness.memory_tools
from harness import store
from harness.adapters.llm import LLMReply, ToolCall
from harness.adapters.memory import OpenAIEmbedder, PgvectorMemory
from harness.config import Settings
from harness.domain import KST, TRIGGER_BODY, TurnContext
from harness.fakes.memory import FakeEmbedder
from harness.fakes.scripted_llm import ScriptedLLM
from harness.memory_tools import register, tool_specs
from harness.tools import ToolRegistry
from harness.turn import TurnLimitError, make_run_turn

URL = os.environ.get("HARNESS_TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5434/harness_test")
WAIT = 10
MIGRATION = Path(harness.memory_tools.__file__).with_name("migrations").joinpath("002_memory.sql").read_text()
SETTINGS = Settings(database_url="unused", llm_provider="scripted")
CHAT = {"type": "chat", "message_id": 7, "text": "기억해줘", "at": "2026-11-28T12:40:58.200+09:00"}
AOM = {
    "type": "aom", "event_id": "e_1", "kind": "event",
    "when": {"start": "2026-11-28T12:41:03.000+09:00", "end": "2026-11-28T12:41:20.000+09:00"},
    "context": {"detail": "x"},
}
SCHEDULE = {"type": "schedule", "schedule_id": "s_3", "fired_at": "2026-11-29T07:00:00.000+09:00"}


def ctx(*bodies: dict, user_id: str = "u_1", run_id: str = "r_1", anchor: int = 0) -> TurnContext:
    bodies = bodies or (CHAT,)
    ids = tuple(f"t_{index + 1}" for index in range(len(bodies)))
    parsed = tuple(TRIGGER_BODY.validate_json(json.dumps(body)) for body in bodies)
    return TurnContext(user_id=user_id, run_id=run_id, anchor_trigger_id=ids[anchor], trigger_ids=ids, triggers=parsed)


async def open_turn(pool: asyncpg.Pool, user_id: str = "u_1", message_id: int = 7) -> TurnContext:
    """A real run row, which the effect journal needs."""
    body = {**CHAT, "message_id": message_id}
    async with pool.acquire() as connection:
        trigger_id, _ = await store.admit_trigger(connection, user_id, "chat", str(message_id), body)
        run_id = await store.open_run(connection, user_id, [trigger_id])
    return TurnContext(
        user_id=user_id, run_id=run_id, anchor_trigger_id=trigger_id, trigger_ids=(trigger_id,),
        triggers=(TRIGGER_BODY.validate_json(json.dumps(body)),),
    )


def registered(pool: asyncpg.Pool, **kwargs) -> ToolRegistry:
    registry = ToolRegistry(pool=pool)
    register(registry, pool=pool, settings=SETTINGS, clock=lambda: datetime.now(KST), **kwargs)
    return registry


@pytest_asyncio.fixture(autouse=True)
async def memory_table(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as connection:
        # Test setup only: harness code and migrations never create the extension.
        await connection.execute("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public")
        await connection.execute(MIGRATION)


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def tools(pool: asyncpg.Pool, embedder: FakeEmbedder) -> dict:
    return {spec.name: spec for spec in tool_specs(PgvectorMemory(pool, embedder))}


async def rows(pool: asyncpg.Pool) -> list[asyncpg.Record]:
    async with pool.acquire() as connection:
        return await connection.fetch("SELECT * FROM harness.memory ORDER BY id")


async def test_add_attaches_when_and_trigger_id(pool, tools) -> None:
    add = tools["memory_add"].handler
    aom = await add(ctx(CHAT, AOM, anchor=1, run_id="r_1"), {"text": "지인과 점심 약속"})
    chat = await add(ctx(CHAT, run_id="r_2"), {"text": "커피는 라떼"})
    schedule = await add(ctx(SCHEDULE, run_id="r_3"), {"text": "아침 알림 받음"})

    assert not aom.is_error and aom.data["trigger_id"] == "t_2"
    assert (aom.data["when_start"], aom.data["when_end"]) == ("2026-11-28T12:41:03.000+09:00", "2026-11-28T12:41:20.000+09:00")
    assert (chat.data["when_start"], chat.data["when_end"]) == (CHAT["at"], CHAT["at"])
    assert (schedule.data["when_start"], schedule.data["when_end"]) == (SCHEDULE["fired_at"], SCHEDULE["fired_at"])
    stored = await rows(pool)
    assert [(row["user_id"], row["trigger_id"]) for row in stored] == [("u_1", "t_2"), ("u_1", "t_1"), ("u_1", "t_1")]
    assert stored[0]["when_start"] == datetime(2026, 11, 28, 12, 41, 3, tzinfo=KST)
    assert stored[0]["when_end"] == datetime(2026, 11, 28, 12, 41, 20, tzinfo=KST)


async def test_search_is_per_user(pool, tools) -> None:
    add, search = tools["memory_add"].handler, tools["memory_search"].handler
    phrase = "비밀번호 힌트는 고양이 이름"
    first = await add(ctx(user_id="u_1"), {"text": phrase})
    second = await add(ctx(user_id="u_2"), {"text": phrase})
    assert first.data["memory_id"] != second.data["memory_id"]

    as_u2 = await search(ctx(user_id="u_2", run_id="r_9"), {"query": phrase, "limit": 20})
    as_u3 = await search(ctx(user_id="u_3", run_id="r_9"), {"query": phrase, "limit": 20})

    assert [item["memory_id"] for item in as_u2.data["memories"]] == [second.data["memory_id"]]
    assert as_u2.data["memories"][0]["score"] == pytest.approx(1.0)
    assert as_u3.data == {"memories": []}


async def test_mail_memory_uses_received_at(tools) -> None:
    # Given a mail-anchored turn and the real memory store.
    body = {"type": "mail", "message_id": "mail-1", "received_at": "2026-11-29T02:15:41.000+09:00"}
    # When the model remembers a fact from that mail.
    result = await tools["memory_add"].handler(ctx(body), {"text": "Reply due today"})
    # Then both ends of the memory's time span use the received timestamp.
    assert not result.is_error
    assert result.data["trigger_id"] == "t_1"
    assert (result.data["when_start"], result.data["when_end"]) == (body["received_at"], body["received_at"])


async def test_model_cannot_choose_user(pool, embedder) -> None:
    registry = registered(pool, embedder=embedder)
    await registry.dispatch(await open_turn(pool, "u_1"), "memory_add", {"text": "u_1 fact", "user_id": "u_2"})
    found = await registry.dispatch(await open_turn(pool, "u_2"), "memory_search", {"query": "u_1 fact", "user_id": "u_1"})

    assert [row["user_id"] for row in await rows(pool)] == ["u_1"]
    assert found.data == {"memories": []}


async def test_empty_text_is_bad_argument(pool, tools) -> None:
    add, search = tools["memory_add"].handler, tools["memory_search"].handler
    for args in ({}, {"text": ""}, {"text": "   "}, {"text": 12}, {"text": "a" * 2001}):
        result = await add(ctx(), args)
        assert result.is_error and result.text.startswith("bad_argument: "), args
    for args in ({}, {"query": ""}, {"query": "a" * 2001}):
        result = await search(ctx(), args)
        assert result.is_error and result.text.startswith("bad_argument: "), args
    assert await rows(pool) == []

    longest = await add(ctx(), {"text": "a" * 2000})
    assert not longest.is_error and len(longest.data["text"]) == 2000


async def test_limit_is_clamped(pool, tools) -> None:
    add, search = tools["memory_add"].handler, tools["memory_search"].handler
    for index in range(25):
        assert not (await add(ctx(), {"text": f"fact number {index}"})).is_error

    async def count(args: dict) -> int:
        result = await search(ctx(), {"query": "fact", **args})
        assert not result.is_error, result.text
        return len(result.data["memories"])

    assert await count({"limit": 0}) == 1
    assert await count({"limit": -3}) == 1
    assert await count({"limit": 21}) == 20
    assert await count({}) == 5
    for bad in ("5", True, 2.5, None):
        result = await search(ctx(), {"query": "fact", "limit": bad})
        assert result.is_error and result.text.startswith("bad_argument: "), bad


async def test_add_is_journaled(pool, tools) -> None:
    spec = tools["memory_add"]
    assert spec.journal is True and tools["memory_search"].journal is False

    class Rollback(Exception):
        pass

    async with pool.acquire() as connection:
        with pytest.raises(Rollback):
            async with connection.transaction():
                result = await spec.handler(ctx(), {"text": "rolled back fact"}, conn=connection)
                assert not result.is_error
                assert await connection.fetchval("SELECT count(*) FROM harness.memory") == 1
                raise Rollback
    assert await rows(pool) == []

    async with pool.acquire() as connection:
        async with connection.transaction():
            result = await spec.handler(ctx(), {"text": "kept fact"}, conn=connection)
    assert [row["text"] for row in await rows(pool)] == ["kept fact"]
    assert result.data["memory_id"] == (await rows(pool))[0]["id"]

    # Through the registry's journal: a replayed run (fresh copy, same run_id) adds nothing new.
    base = registered(pool, embedder=FakeEmbedder())
    turn = await open_turn(pool)
    first = await base.copy().dispatch(turn, "memory_add", {"text": "journaled fact"})
    replayed = await base.copy().dispatch(turn, "memory_add", {"text": "journaled fact, reworded on replay"})
    assert replayed == first and not first.is_error
    assert [row["text"] for row in await rows(pool)] == ["kept fact", "journaled fact"]


async def test_add_with_existing_idem_is_reused(pool, tools, embedder) -> None:
    add = tools["memory_add"].handler
    first = await add(ctx(run_id="r_5"), {"text": "같은 사실"})
    again = await add(ctx(run_id="r_5"), {"text": "같은 사실"})
    assert again == first
    assert embedder.calls == ["같은 사실"]

    memory = PgvectorMemory(pool, embedder)
    when = datetime(2026, 11, 28, 9, 0, tzinfo=KST)
    original = await memory.add("u_1", "original", when, when, "t_1", "idem-1")
    changed = await memory.add("u_1", "changed text", when, when, "t_9", "idem-1")
    other_user = await memory.add("u_2", "original", when, when, "t_1", "idem-1")

    assert changed == original and changed.text == "original"
    assert other_user.memory_id != original.memory_id
    assert [(row["user_id"], row["text"]) for row in await rows(pool)] == [
        ("u_1", "같은 사실"), ("u_1", "original"), ("u_2", "original"),
    ]


async def test_missing_vector_type_is_memory_unavailable(pool, tools) -> None:
    async with pool.acquire() as connection:
        await connection.execute("DROP TABLE harness.memory")
        async with connection.transaction():
            # Hide the extension's schema so type `vector` does not resolve, as on a server without pgvector.
            await connection.execute("SET LOCAL search_path = pg_catalog")
            assert await connection.fetchval("SELECT to_regtype('vector')") is None
            await connection.execute(MIGRATION)
        assert await connection.fetchval("SELECT to_regclass('harness.memory')") is None

    added = await tools["memory_add"].handler(ctx(), {"text": "fact"})
    found = await tools["memory_search"].handler(ctx(), {"query": "fact"})
    assert added.is_error and added.text.startswith("memory_unavailable: ")
    assert found.is_error and found.text.startswith("memory_unavailable: ")


class PoolProbeEmbedder(FakeEmbedder):
    """Records how many connections of `pool` are checked out while each embedding runs."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        super().__init__()
        self.pool = pool
        self.checked_out: list[int] = []

    async def embed(self, text: str) -> list[float]:
        self.checked_out.append(self.pool.get_size() - self.pool.get_idle_size())
        return await super().embed(text)


class HungEmbedder(PoolProbeEmbedder):
    """Signals `entered`, then never returns."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        super().__init__(pool)
        self.entered = asyncio.Event()

    async def embed(self, text: str) -> list[float]:
        self.checked_out.append(self.pool.get_size() - self.pool.get_idle_size())
        self.entered.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


@pytest_asyncio.fixture
async def single_pool(pool: asyncpg.Pool) -> AsyncIterator[asyncpg.Pool]:
    """A one-connection pool: a connection held across the embedding would show as checked out."""
    async with asyncpg.create_pool(URL, min_size=1, max_size=1, timeout=5, command_timeout=5) as small:
        yield small


async def test_no_connection_held_while_embedding(pool, single_pool) -> None:
    probe = PoolProbeEmbedder(single_pool)
    registry = registered(single_pool, embedder=probe)
    turn = await open_turn(pool)

    added = await registry.copy().dispatch(turn, "memory_add", {"text": "커피는 라떼"})
    found = await registry.copy().dispatch(turn, "memory_search", {"query": "커피는 라떼"})

    assert not added.is_error and not found.is_error, (added.text, found.text)
    assert [item["memory_id"] for item in found.data["memories"]] == [added.data["memory_id"]]
    assert probe.calls == ["커피는 라떼", "커피는 라떼"]
    assert probe.checked_out == [0, 0]
    async with pool.acquire() as connection:
        assert await connection.fetchval("SELECT count(*) FROM harness.tool_effects") == 1


async def test_hung_embedder_ends_at_turn_deadline_and_frees_the_pool(pool, single_pool) -> None:
    # Given a memory_add whose embedding never returns. The turn deadline is the behavior under test.
    hung = HungEmbedder(single_pool)
    llm = ScriptedLLM([LLMReply(tool_calls=[ToolCall(id="c1", name="memory_add", args={"text": "fact"})])])
    run_turn = make_run_turn(
        pool=single_pool, registry=registered(single_pool, embedder=hung), llm=llm, servers=[],
        settings=SETTINGS.model_copy(update={"turn_timeout_s": 1.0}), clock=lambda: datetime.now(KST),
    )
    turn = await open_turn(pool)
    task = asyncio.create_task(run_turn(turn))
    await asyncio.wait_for(hung.entered.wait(), WAIT)
    # Then the turn ends by its deadline, nothing was written, and no connection stays checked out.
    with pytest.raises(TurnLimitError):
        await asyncio.wait_for(task, WAIT)
    assert hung.checked_out == [0]
    assert single_pool.get_size() - single_pool.get_idle_size() == 0
    async with pool.acquire() as connection:
        assert await connection.fetchval("SELECT count(*) FROM harness.tool_effects") == 0
    assert await rows(pool) == []


async def test_missing_key_is_memory_unavailable(pool, monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    registry = registered(pool)
    turn = await open_turn(pool)

    added = await registry.dispatch(turn, "memory_add", {"text": "fact"})
    found = await registry.dispatch(turn, "memory_search", {"query": "fact"})

    assert added.text == "memory_unavailable: OPENAI_API_KEY is not set"
    assert found.text == "memory_unavailable: OPENAI_API_KEY is not set"
    assert await rows(pool) == []
    assert OpenAIEmbedder(SETTINGS).dims == SETTINGS.embed_dims
