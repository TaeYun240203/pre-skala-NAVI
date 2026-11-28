import json
from datetime import datetime

import httpx
import pytest

from dev.load_stock_master import parse_master
from harness import scheduler, store
from harness.adapters.llm import LLMReply, ToolCall
from harness.adapters.mcp import McpServer
from harness.domain import KST, TRIGGER_BODY, TurnContext
from harness.fakes import chat_mcp
from harness.fakes.runtime import serve_app
from harness.fakes.scripted_llm import ScriptedLLM
from harness.stock_tools import register
from harness.tools import ToolRegistry
from harness.turn import make_run_turn
from test_stock_tools import NOW, SETTINGS, TEXT, Wire, ctx, stocks


@pytest.mark.parametrize("drop", [True, False])
async def test_scheduled_turn_delivers_one_notification_even_after_replay(pool, stocks, drop):
    wire = Wire()
    wire.now = NOW.replace(hour=14)
    if not drop:
        wire.price = wire.prev
    registry = ToolRegistry(pool=pool)
    register(registry, pool=pool, settings=SETTINGS, clock=lambda: wire.now, transport=wire.transport)
    async with pool.acquire() as conn:
        body = {"type": "aom", "event_id": "heard-stock", "kind": "event", "category": "interest",
                "when": {"start": wire.now.isoformat(), "end": wire.now.isoformat()}, "context": {"what": "삼성전자"}}
        trigger_id, _ = await store.admit_trigger(conn, "u_1", "aom", "heard-stock", body)
        run_id = await store.open_run(conn, "u_1", [trigger_id])
    heard = TurnContext(user_id="u_1", run_id=run_id, anchor_trigger_id=trigger_id, trigger_ids=(trigger_id,),
                        triggers=(TRIGGER_BODY.validate_json(json.dumps(body)),))
    watched = await registry.copy().dispatch(heard, "stock_watch", {"name": "삼성전자", "heard_context": "회사에서"})
    replayed = await registry.copy().dispatch(heard, "stock_watch", {"name": "삼성전자", "heard_context": "회사에서"})
    assert watched == replayed and not watched.is_error
    wire.now = NOW
    fired = await scheduler.fire_due(pool, wire.now)
    assert len(fired) == 1
    user_id, trigger_id = fired[0]
    async with pool.acquire() as conn:
        run_id = await store.open_run(conn, user_id, [trigger_id])
        raw = await conn.fetchval("SELECT body FROM harness.triggers WHERE trigger_id=$1", trigger_id)
    turn_ctx = TurnContext(user_id=user_id, run_id=run_id, anchor_trigger_id=trigger_id, trigger_ids=(trigger_id,),
                           triggers=(TRIGGER_BODY.validate_json(raw),))
    replies = [LLMReply(tool_calls=[ToolCall(id="check", name="stock_check", args={"code": "005930"})])]
    if drop:
        replies.append(LLMReply(tool_calls=[ToolCall(id="send", name="send_chat", args={"text": TEXT, "notify": "alert"})]))
    replies.append(LLMReply(text=""))
    async with serve_app(chat_mcp.create_app(clock=lambda: NOW)) as base:
        turn = make_run_turn(pool=pool, registry=registry, settings=SETTINGS, llm=ScriptedLLM(replies),
                             servers=[McpServer("chat", base + "/chat/mcp")], clock=lambda: NOW)
        assert await turn(turn_ctx) == ("replied" if drop else "silent")
        retry = make_run_turn(pool=pool, registry=registry, settings=SETTINGS, llm=ScriptedLLM([]),
                              servers=[McpServer("chat", base + "/chat/mcp")], clock=lambda: NOW)
        assert await retry(turn_ctx) == ("replied" if drop else "silent")
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            messages = (await client.get(base + "/_test/messages", params={"user_id": "u_1"})).json()["messages"]
    assert len(messages) == int(drop)
    if drop:
        assert messages[0]["text"] == TEXT and messages[0]["notify"] == "alert"
        assert messages[0]["dedupe_key"] == trigger_id + "-1"


@pytest.mark.parametrize("tail_size", [228, 222])
@pytest.mark.parametrize("newline", ["\n", "\r\n", ""])
def test_master_cp949_character_slices_preserve_korean_name(tail_size, newline):
    prefix = "005930   KR7005930003삼성전자     "
    content = (prefix + "0" * (tail_size - 1) + newline).encode("cp949")
    assert parse_master(content, tail_size) == [("005930", "삼성전자", "KR7005930003")]


@pytest.mark.parametrize("content", [b"short\n", b" " * 260, b"\xff"])
def test_master_rejects_invalid_layout(content):
    with pytest.raises(ValueError):
        parse_master(content, 228)


@pytest.mark.parametrize("now,expected", [
    (datetime(2026, 11, 30, 12, tzinfo=KST), datetime(2026, 11, 30, 16, 5, tzinfo=KST)),
    (datetime(2026, 11, 28, 12, tzinfo=KST), datetime(2026, 11, 30, 16, 5, tzinfo=KST)),
])
async def test_custom_check_time_and_weekend_schedule(pool, stocks, now, expected):
    registry = ToolRegistry()
    register(registry, pool=pool, settings=SETTINGS.model_copy(update={"stock_check_time": "16:05"}), clock=lambda: now)
    result = await registry.dispatch(ctx(), "stock_watch", {"name": "삼성전자"})
    async with pool.acquire() as conn:
        row = await store.get_schedule(conn, "u_1", result.data["schedule_id"])
    assert row["next_at"] == expected


async def test_watch_transaction_rolls_back_schedule_and_watch_together(pool, stocks):
    registry = ToolRegistry()
    register(registry, pool=pool, settings=SETTINGS, clock=lambda: NOW)
    async with pool.acquire() as conn:
        transaction = conn.transaction()
        await transaction.start()
        await registry.get("stock_watch").handler(ctx(), {"name": "삼성전자"}, conn=conn)
        await transaction.rollback()
        assert await conn.fetchval("SELECT count(*) FROM harness.stock_watches") == 0
        assert await conn.fetchval("SELECT count(*) FROM harness.schedules") == 0
