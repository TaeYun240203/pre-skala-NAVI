"""Restart recovery (C §3.6) and the effect journal for `journal=True` tools.

A "life" is one harness process: lifespan start (migrate, tool modules, recovery), work,
lifespan stop. Leaving a life while a tool blocks cancels the turn mid-tool, which leaves
the run open exactly as a crash does; the next life must finish it.
"""

import asyncio
import json
import logging
import os
import sys
import types
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import asyncpg
import httpx
import httpx2
import pytest
import pytest_asyncio
from fastapi import FastAPI

import harness.app as app_module
from harness import store
from harness.adapters.mcp import McpServer, ToolResult
from harness.app import create_app
from harness.config import Settings
from harness.domain import KST, TRIGGER_BODY, TurnContext, source_key
from harness.fakes import chat_mcp
from harness.fakes.runtime import serve_app
from harness.tools import ToolRegistry, ToolSpec

URL = os.environ.get("HARNESS_TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5434/harness_test")
WAIT = 15
NOW = datetime(2026, 11, 28, 12, 41, 30, tzinfo=KST)
NEVER_DUE = datetime(2099, 1, 1, tzinfo=KST)
USER = "u_1"
TOKEN = "test-internal-token"
AUTH = {"X-Internal-Token": TOKEN}


def chat(message_id: int, text: str = "hi") -> dict:
    return {"type": "chat", "message_id": message_id, "text": text, "at": "2026-11-28T12:40:58.200+09:00"}


def step(*calls: tuple[str, dict]) -> dict:
    return {"text": None, "tool_calls": [{"id": f"c{n}", "name": name, "args": args} for n, (name, args) in enumerate(calls, 1)]}


def send(text: str) -> tuple[str, dict]:
    return ("send_chat", {"text": text})


END = {"text": "end", "tool_calls": []}


def gate_tool(entered: asyncio.Event | None = None) -> ToolSpec:
    """`entered` given: signal, then never return (the process dies here). None: pass."""
    async def handler(ctx, args: dict, *, conn=None) -> ToolResult:
        if entered is None:
            return ToolResult(text="passed")
        entered.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")
    return ToolSpec("gate", "Test gate.", {"type": "object", "properties": {}}, handler)


def journaled_tool(executions: list[dict]) -> ToolSpec:
    """A journaled tool whose effect is a schedule row written through `conn`."""
    async def handler(ctx, args: dict, *, conn=None) -> ToolResult:
        row = await store.create_schedule(conn, ctx.user_id, args["title"], "task", "once", NEVER_DUE)
        executions.append(args)
        return ToolResult(data={"schedule_id": row["schedule_id"], "title": args["title"]})
    schema = {"type": "object", "properties": {"title": {"type": "string"}}}
    return ToolSpec("jtool", "Journaled test tool.", schema, handler, journal=True)


@dataclass
class Restarts:
    chat_base: str
    tmp_path: Path
    monkeypatch: pytest.MonkeyPatch
    lives: int = 0

    @asynccontextmanager
    async def life(self, replies: list[dict], *specs: ToolSpec) -> AsyncIterator[FastAPI]:
        """One process: this life's script, these in-process tools (through the module loader)."""
        self.lives += 1
        path = self.tmp_path / f"script-{self.lives}.json"
        path.write_text(json.dumps(replies))
        self.monkeypatch.setenv("HARNESS_SCRIPT_PATH", str(path))
        module = types.ModuleType(f"recovery_test_tools_{self.lives}")
        module.register = lambda registry, *, pool, settings, clock: registry.extend(specs)
        self.monkeypatch.setitem(sys.modules, module.__name__, module)
        self.monkeypatch.setattr(app_module, "TOOL_MODULES", (module.__name__,))
        app = create_app(Settings(
            database_url=URL, llm_provider="scripted", chat_mcp_url=self.chat_base + "/chat/mcp", backend_mcp_url=None,
            internal_token=TOKEN,
        ))
        async with app.router.lifespan_context(app):
            yield app

    async def messages(self, user_id: str = USER) -> list[str]:
        async with httpx2.AsyncClient(base_url=self.chat_base, trust_env=False, timeout=5) as http:
            found = (await http.get("/_test/messages", params={"user_id": user_id})).json()["messages"]
        return [m["text"] for m in found if m["role"] == "agent"]


@pytest_asyncio.fixture
async def restarts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Restarts]:
    # serve_app's task group must be entered and exited by one task; fixture setup and teardown may differ.
    base: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    stop = asyncio.Event()

    async def own_chat_server() -> None:
        async with serve_app(chat_mcp.create_app(), port=0) as url:
            base.set_result(url)
            await stop.wait()
    owner = asyncio.create_task(own_chat_server())
    yield Restarts(await asyncio.wait_for(base, WAIT), tmp_path, monkeypatch)
    stop.set()
    await asyncio.wait_for(owner, WAIT)


async def post(app: FastAPI, body: dict, user_id: str = USER) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        return await client.post("/harness/v1/triggers", headers={"X-User-Id": user_id, **AUTH}, json=body)


async def settle(app: FastAPI, user_id: str = USER) -> None:
    await asyncio.wait_for(app.state.queues.drain(user_id), WAIT)


async def crash_at_gate(restarts: Restarts, replies: list[dict], *specs: ToolSpec, trigger: dict | None = None) -> str:
    """Life that runs one trigger until the gate tool, then dies there. Returns the trigger_id."""
    entered = asyncio.Event()
    async with restarts.life(replies, gate_tool(entered), *specs) as app:
        response = await post(app, trigger or chat(1))
        await asyncio.wait_for(entered.wait(), WAIT)
    assert response.status_code == 202
    return response.json()["trigger_id"]


async def admit(pool: asyncpg.Pool, body: dict, user_id: str = USER) -> str:
    async with pool.acquire() as connection:
        trigger_id, _ = await store.admit_trigger(connection, user_id, body["type"], source_key(TRIGGER_BODY.validate_json(json.dumps(body))), body)
    return trigger_id


async def trigger_state(pool: asyncpg.Pool, trigger_id: str) -> asyncpg.Record:
    async with pool.acquire() as connection:
        return await connection.fetchrow(
            "SELECT t.outcome, t.run_id, r.ended_at, r.trigger_ids, r.error FROM harness.triggers t "
            "LEFT JOIN harness.runs r ON r.run_id=t.run_id WHERE t.trigger_id=$1", trigger_id,
        )


async def count(pool: asyncpg.Pool, table: str) -> int:
    async with pool.acquire() as connection:
        return await connection.fetchval(f"SELECT count(*) FROM harness.{table}")


def tool_texts(request: dict, name: str) -> list[str]:
    return [m["content"][0]["text"] for m in request["messages"] if m["role"] == "tool" and m["name"] == name]


async def test_unprocessed_trigger_runs_after_restart(pool: asyncpg.Pool, restarts: Restarts) -> None:
    # Given a trigger that was answered 202 but never ran (the process died right after admission).
    trigger_id = await admit(pool, chat(1))
    # When the harness starts again.
    async with restarts.life([step(send("late answer")), END]) as app:
        await settle(app)
    # Then it ran and was answered.
    state = await trigger_state(pool, trigger_id)
    assert (state["outcome"], state["error"]) == ("replied", None)
    assert await restarts.messages() == ["late answer"]


async def test_replay_reuses_frozen_batch(pool: asyncpg.Pool, restarts: Restarts) -> None:
    # Given an open run over two chat triggers, and a third chat trigger admitted after it opened.
    first, second = await admit(pool, chat(1, "one")), await admit(pool, chat(2, "two"))
    async with pool.acquire() as connection:
        run_id = await store.open_run(connection, USER, [first, second])
    third = await admit(pool, chat(3, "three"))
    # When the harness restarts.
    async with restarts.life([]) as app:
        await settle(app)
        requests = app.state.llm.requests
    # Then the open run ran first with the same run_id and exactly its batch; the third got its own run.
    batches = [[t for t in (first, second, third) if f'"{t}"' in str(r["messages"][0]["content"])] for r in requests]
    assert batches == [[first, second], [third]]
    for trigger_id in (first, second):
        state = await trigger_state(pool, trigger_id)
        assert (state["run_id"], state["outcome"], list(state["trigger_ids"])) == (run_id, "silent", [first, second])
    third_state = await trigger_state(pool, third)
    assert third_state["run_id"] != run_id and third_state["outcome"] == "silent"
    assert await count(pool, "runs") == 2


async def test_replay_does_not_send_twice(pool: asyncpg.Pool, restarts: Restarts) -> None:
    # Given a turn that delivered a message and then died inside the next tool.
    trigger_id = await crash_at_gate(restarts, [step(send("hello"), ("gate", {}))])
    assert await restarts.messages() == ["hello"]
    assert (await trigger_state(pool, trigger_id))["outcome"] is None
    # When the harness restarts.
    async with restarts.life([END], gate_tool()) as app:
        await settle(app)
        requests = app.state.llm.requests
    # Then the stored step is re-executed, the chat server dedupes the send, and the turn finishes.
    assert await restarts.messages() == ["hello"]
    assert await count(pool, "outbox") == 1
    assert (await trigger_state(pool, trigger_id))["outcome"] == "replied"
    assert len(requests) == 1


async def test_repeated_interruptions_still_finish_once(pool: asyncpg.Pool, restarts: Restarts) -> None:
    # Given a turn that dies at the same tool twice in a row (journaled effect and send before it).
    executions: list[dict] = []
    trigger_id = await crash_at_gate(restarts, [step(("jtool", {"title": "a"}), send("hello"), ("gate", {}))], journaled_tool(executions))
    second = asyncio.Event()
    async with restarts.life([step(send("stale"))], gate_tool(second), journaled_tool(executions)) as app:
        await asyncio.wait_for(second.wait(), WAIT)
        assert app.state.llm.requests == []
    # When a third process finally gets past the gate.
    async with restarts.life([END], gate_tool(), journaled_tool(executions)) as app:
        await settle(app)
    # Then everything before the gate happened exactly once.
    assert executions == [{"title": "a"}]
    assert await restarts.messages() == ["hello"]
    assert (await count(pool, "schedules"), await count(pool, "tool_effects"), await count(pool, "runs")) == (1, 1, 1)
    assert (await trigger_state(pool, trigger_id))["outcome"] == "replied"


async def test_replay_reuses_stored_replies_when_model_would_answer_differently(pool: asyncpg.Pool, restarts: Restarts) -> None:
    # Given step 1 stored (send, then a tool that died).
    stored = step(send("first answer"), ("gate", {}))
    trigger_id = await crash_at_gate(restarts, [stored])
    # When the restarted model would end silently right away.
    async with restarts.life([{"text": "nothing to say", "tool_calls": []}], gate_tool()) as app:
        await settle(app)
        requests = app.state.llm.requests
    # Then step 1 comes from storage: the model is asked only for step 2, after the stored step.
    [request] = requests
    assistant = request["messages"][1]
    assert assistant["role"] == "assistant"
    assert assistant["tool_calls"] == stored["tool_calls"]
    assert (await trigger_state(pool, trigger_id))["outcome"] == "replied"
    assert await restarts.messages() == ["first answer"]


async def test_replay_after_partial_tool_execution(pool: asyncpg.Pool, restarts: Restarts) -> None:
    # Given a step whose first two calls ran before the process died at the third.
    executions: list[dict] = []
    calls = [("jtool", {"title": "a"}), send("one"), ("gate", {}), ("jtool", {"title": "b"}), send("two")]
    trigger_id = await crash_at_gate(restarts, [step(*calls)], journaled_tool(executions))
    assert executions == [{"title": "a"}] and await restarts.messages() == ["one"]
    # When the harness restarts.
    async with restarts.life([END], gate_tool(), journaled_tool(executions)) as app:
        await settle(app)
        [request] = app.state.llm.requests
    # Then the done calls are not repeated and the rest run once.
    assert executions == [{"title": "a"}, {"title": "b"}]
    assert await restarts.messages() == ["one", "two"]
    assert [json.loads(text)["title"] for text in tool_texts(request, "jtool")] == ["a", "b"]
    assert (await count(pool, "schedules"), await count(pool, "outbox")) == (2, 2)
    assert (await trigger_state(pool, trigger_id))["outcome"] == "replied"


async def test_replay_with_changed_text_counts_as_delivered(pool: asyncpg.Pool, restarts: Restarts) -> None:
    # Given an open run whose first send key already holds another text in the chat server.
    trigger_id = await admit(pool, chat(1))
    async with pool.acquire() as connection:
        await store.open_run(connection, USER, [trigger_id])
    async with McpServer("chat", restarts.chat_base + "/chat/mcp", timeout_s=5).session(USER) as session:
        sent = await session.call_tool("send_chat", {"text": "old text", "kind": "reply", "trigger_id": trigger_id, "dedupe_key": f"{trigger_id}-1"})
    assert not sent.is_error
    # When the replayed turn sends a different text under the same key.
    async with restarts.life([step(send("new text")), END]) as app:
        await settle(app)
        [_, second] = app.state.llm.requests
    # Then the chat server keeps the first text and the harness counts it as delivered.
    assert tool_texts(second, "send_chat")[0].startswith("dedupe_conflict")
    assert await restarts.messages() == ["old text"]
    assert (await trigger_state(pool, trigger_id))["outcome"] == "replied"


async def test_journaled_tool_runs_once_across_replay(pool: asyncpg.Pool, restarts: Restarts) -> None:
    # Given two calls of one journaled tool (same args: two effects), then death in step 2.
    executions: list[dict] = []
    replies = [step(("jtool", {"title": "same"}), ("jtool", {"title": "same"})), step(("gate", {}))]
    await crash_at_gate(restarts, replies, journaled_tool(executions))
    first_results = await stored_effects(pool)
    # When a restart replays with a script that would do other things.
    async with restarts.life([step(("jtool", {"title": "other"})), END], gate_tool(), journaled_tool(executions)) as app:
        await settle(app)
        requests = app.state.llm.requests
    # Then the stored steps drove the replay and each journaled call ran exactly once.
    assert executions == [{"title": "same"}, {"title": "same"}, {"title": "other"}]
    effects = await stored_effects(pool)
    assert [(tool, seq) for tool, seq, _ in effects] == [("jtool", 1), ("jtool", 2), ("jtool", 3)]
    assert effects[:2] == first_results
    replayed = [json.loads(text) for text in tool_texts(requests[0], "jtool")]
    assert replayed == [result["data"] for _, _, result in first_results]
    assert await count(pool, "schedules") == 3


async def stored_effects(pool: asyncpg.Pool) -> list[tuple[str, int, dict]]:
    async with pool.acquire() as connection:
        rows = await connection.fetch("SELECT tool, tool_seq, result FROM harness.tool_effects ORDER BY tool, tool_seq")
    return [(row["tool"], row["tool_seq"], json.loads(row["result"])) for row in rows]


async def open_ctx(pool: asyncpg.Pool) -> TurnContext:
    body = chat(1)
    trigger_id = await admit(pool, body)
    async with pool.acquire() as connection:
        run_id = await store.open_run(connection, USER, [trigger_id])
    return TurnContext(
        user_id=USER, run_id=run_id, anchor_trigger_id=trigger_id, trigger_ids=(trigger_id,),
        triggers=(TRIGGER_BODY.validate_json(json.dumps(body)),),
    )


@pytest.mark.parametrize("crash", ["error", "cancel"])
async def test_crash_between_effect_and_journal_leaves_neither(pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch, crash: str) -> None:
    # Given a journaled tool whose effect is written, and a journal write that never completes.
    ctx = await open_ctx(pool)
    executions: list[dict] = []
    registry = ToolRegistry(pool=pool)
    registry.add(journaled_tool(executions))
    real_put_effect, reached = store.put_effect, asyncio.Event()

    async def lost_put_effect(*args, **kwargs) -> bool:
        reached.set()
        if crash == "error":
            raise ConnectionResetError("connection lost before the journal row")
        await asyncio.Event().wait()
        raise AssertionError("unreachable")
    monkeypatch.setattr(store, "put_effect", lost_put_effect)
    task = asyncio.create_task(registry.copy().dispatch(ctx, "jtool", {"title": "a"}))
    await asyncio.wait_for(reached.wait(), WAIT)
    if crash == "cancel":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, WAIT)
    else:
        assert (await asyncio.wait_for(task, WAIT)).is_error
    # Then neither the effect nor the journal row exists.
    assert executions == [{"title": "a"}]
    assert (await count(pool, "schedules"), await count(pool, "tool_effects")) == (0, 0)
    # And the replay executes it once, for good.
    monkeypatch.setattr(store, "put_effect", real_put_effect)
    result = await asyncio.wait_for(registry.copy().dispatch(ctx, "jtool", {"title": "a"}), WAIT)
    assert not result.is_error
    assert (await count(pool, "schedules"), await count(pool, "tool_effects")) == (1, 1)


async def test_replay_with_changed_args_returns_first_result(pool: asyncpg.Pool) -> None:
    # Given a journaled call already recorded for this run.
    ctx = await open_ctx(pool)
    executions: list[dict] = []
    registry = ToolRegistry(pool=pool)
    registry.add(journaled_tool(executions))
    first = await registry.copy().dispatch(ctx, "jtool", {"title": "a"})
    # When the replay makes the same call (same tool, same position) with other arguments.
    replay = await registry.copy().dispatch(ctx, "jtool", {"title": "b"})
    # Then it returns the first result without executing.
    assert replay == first and not first.is_error
    assert executions == [{"title": "a"}]
    async with pool.acquire() as connection:
        assert [row["title"] for row in await connection.fetch("SELECT title FROM harness.schedules")] == ["a"]


def prepared_tool(log: list[tuple[str, object]], *, fail: bool = False) -> ToolSpec:
    """A journaled tool whose `prepare` result is written as the effect; `fail` makes prepare raise."""
    async def prepare(ctx, args: dict) -> str:
        log.append(("prepare", args["title"]))
        if fail:
            raise ConnectionError("remote step failed")
        return args["title"].upper()

    async def handler(ctx, args: dict, *, conn=None, prepared=None) -> ToolResult:
        log.append(("handler", prepared))
        row = await store.create_schedule(conn, ctx.user_id, prepared, "task", "once", NEVER_DUE)
        return ToolResult(data={"schedule_id": row["schedule_id"], "title": prepared})
    schema = {"type": "object", "properties": {"title": {"type": "string"}}}
    return ToolSpec("ptool", "Prepared test tool.", schema, handler, journal=True, prepare=prepare)


async def test_prepare_is_skipped_when_effect_is_recorded(pool: asyncpg.Pool) -> None:
    # Given a prepared journaled call already recorded for this run.
    ctx = await open_ctx(pool)
    log: list[tuple[str, object]] = []
    registry = ToolRegistry(pool=pool)
    registry.add(prepared_tool(log))
    first = await registry.copy().dispatch(ctx, "ptool", {"title": "a"})
    assert not first.is_error and log == [("prepare", "a"), ("handler", "A")]
    # When the replay makes the same call with other arguments.
    replay = await registry.copy().dispatch(ctx, "ptool", {"title": "b"})
    # Then it returns the stored result; neither prepare nor the handler runs again.
    assert replay == first
    assert log == [("prepare", "a"), ("handler", "A")]
    assert (await count(pool, "schedules"), await count(pool, "tool_effects")) == (1, 1)


async def test_prepare_failure_records_nothing(pool: asyncpg.Pool) -> None:
    # Given a prepare step that raises.
    ctx = await open_ctx(pool)
    log: list[tuple[str, object]] = []
    registry = ToolRegistry(pool=pool)
    registry.add(prepared_tool(log, fail=True))
    failed = await registry.copy().dispatch(ctx, "ptool", {"title": "a"})
    # Then the model gets an error, the handler never ran and nothing is journaled.
    assert failed.is_error and failed.text.startswith("internal:")
    assert log == [("prepare", "a")]
    assert (await count(pool, "schedules"), await count(pool, "tool_effects")) == (0, 0)
    # And the replay of the same position runs it for good.
    registry.replace(prepared_tool(log))
    result = await registry.copy().dispatch(ctx, "ptool", {"title": "a"})
    assert not result.is_error and log[1:] == [("prepare", "a"), ("handler", "A")]
    assert (await count(pool, "schedules"), await count(pool, "tool_effects")) == (1, 1)


async def test_journal_is_user_scoped(pool: asyncpg.Pool) -> None:
    # A context whose user does not own the run cannot read or write that run's journal.
    ctx = await open_ctx(pool)
    executions: list[dict] = []
    registry = ToolRegistry(pool=pool)
    registry.add(journaled_tool(executions))
    await registry.copy().dispatch(ctx, "jtool", {"title": "a"})
    other = ctx.model_copy(update={"user_id": "u_2"})
    result = await registry.copy().dispatch(other, "jtool", {"title": "b"})
    assert result.is_error and executions == [{"title": "a"}, {"title": "b"}]
    assert (await count(pool, "schedules"), await count(pool, "tool_effects")) == (1, 1)


async def test_triggers_get_503_until_recovery_done(pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch) -> None:
    # Given a trigger left over from the previous process and a recovery that is held open.
    leftover = await admit(pool, chat(1))
    held, release = asyncio.Event(), asyncio.Event()
    real_users = store.users_with_pending_triggers

    async def slow_users(connection: asyncpg.Connection) -> list[str]:
        held.set()
        await release.wait()
        return await real_users(connection)
    monkeypatch.setattr(store, "users_with_pending_triggers", slow_users)
    ran: list[tuple[str, ...]] = []

    async def run_turn(ctx: TurnContext) -> str:
        ran.append(ctx.trigger_ids)
        return "silent"
    app = create_app(Settings(database_url=URL, llm_provider="scripted", internal_token=TOKEN), run_turn=run_turn)
    started, stop = asyncio.Event(), asyncio.Event()

    async def process() -> None:
        async with app.router.lifespan_context(app):
            started.set()
            await stop.wait()
    task = asyncio.create_task(process())
    try:
        await asyncio.wait_for(held.wait(), WAIT)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # While recovery runs, health and the trigger entry refuse.
            assert (await client.get("/harness/health")).status_code == 503
            assert (await client.post("/harness/v1/triggers", headers={"X-User-Id": USER, **AUTH}, json=chat(2))).status_code == 503
            release.set()
            await asyncio.wait_for(started.wait(), WAIT)
            # After it, both accept, and the leftover runs before the new trigger.
            assert (await client.get("/harness/health")).status_code == 200
            response = await client.post("/harness/v1/triggers", headers={"X-User-Id": USER, **AUTH}, json=chat(3))
            await settle(app)
    finally:
        release.set()
        stop.set()
        await asyncio.wait_for(task, WAIT)
    assert response.status_code == 202
    assert ran == [(leftover,), (response.json()["trigger_id"],)]
    assert await count(pool, "triggers") == 2


async def test_tool_modules_missing_or_without_register_are_skipped(pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    registered: list[dict] = []
    present, bare = types.ModuleType("recovery_test_present"), types.ModuleType("recovery_test_bare")
    present.register = lambda registry, **kwargs: registered.append(kwargs)
    monkeypatch.setitem(sys.modules, present.__name__, present)
    monkeypatch.setitem(sys.modules, bare.__name__, bare)
    names = ("recovery_test_absent_module", bare.__name__, present.__name__)
    with caplog.at_level(logging.INFO, logger="harness.app"):
        loaded = app_module.load_tool_modules(ToolRegistry(pool=pool), pool=pool, settings=None, clock=lambda: NOW, names=names)
    assert loaded == [present.__name__]
    assert [set(kwargs) for kwargs in registered] == [{"pool", "settings", "clock"}]
    skipped = [r for r in caplog.records if r.name == "harness.app" and r.levelno == logging.INFO]
    assert len(skipped) == 2


async def test_tool_module_register_failure_aborts_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    broken = types.ModuleType("recovery_test_broken")

    def register(registry, *, pool, settings, clock) -> None:
        raise RuntimeError("cannot register")
    broken.register = register
    monkeypatch.setitem(sys.modules, broken.__name__, broken)
    monkeypatch.setattr(app_module, "TOOL_MODULES", (broken.__name__,))
    monkeypatch.delenv("HARNESS_SCRIPT_PATH", raising=False)
    app = create_app(Settings(database_url=URL, llm_provider="scripted", backend_mcp_url=None))
    with pytest.raises(RuntimeError, match="cannot register"):
        async with app.router.lifespan_context(app):
            raise AssertionError("startup should have failed")
