import asyncio
import json
from datetime import datetime, timedelta

import asyncpg
import pytest

from harness import backend_tools, scheduler, watch
from harness.adapters.mcp import ToolResult
from harness.domain import KST
from harness.fakes import backend
from harness.fakes.runtime import serve_app
from harness.fakes.scripted_llm import ScriptedLLM
from harness.tools import ToolRegistry, ToolSpec
from test_aom_tools import add_location, aom_schema, no_aom  # noqa: F401  (fixtures)
from harness.app import create_app
from harness.config import Settings
from test_triggers_api import CHAT, PATH, TOKEN, URL, USER, Enqueue, started
from test_turn import BOUND, call, chat_messages, chat_server, reply, start_turn, turn

START = datetime(2026, 11, 28, 10, 30, tzinfo=KST)  # harness.fakes.backend's one event, at "Room 301"


async def schedules(pool: asyncpg.Pool, user_id: str = "u_1") -> list[tuple[str, str, datetime]]:
    async with pool.acquire() as connection:
        rows = await connection.fetch(
            "SELECT title, repeat, next_at FROM harness.schedules WHERE user_id=$1 ORDER BY next_at", user_id,
        )
    return [(row["title"], row["repeat"], row["next_at"]) for row in rows]


async def test_seed_briefings_once_per_user(pool: asyncpg.Pool) -> None:
    now = datetime(2026, 11, 28, 9, 0, tzinfo=KST)
    async with pool.acquire() as connection:
        assert await scheduler.seed_briefings(connection, "u_1", now) is True
        assert await scheduler.seed_briefings(connection, "u_1", now) is False
    assert await schedules(pool) == [
        ("저녁 정리", "daily", datetime(2026, 11, 28, 22, 0, tzinfo=KST)),
        ("아침 브리핑", "daily", datetime(2026, 11, 29, 7, 30, tzinfo=KST)),
    ]


async def test_trigger_seeds_briefings_only_when_enabled(pool: asyncpg.Pool) -> None:
    for enabled, expected in ((False, 0), (True, 2)):
        app = create_app(Settings(database_url=URL, llm_provider="scripted", internal_token=TOKEN, briefings=enabled))
        app.state.enqueue = Enqueue(pool)
        async with started(app) as client:
            response = await client.post(PATH, headers=USER, json=CHAT | {"message_id": 200 + expected})
        assert response.status_code == 202
        assert len(await schedules(pool)) == expected


PERSON = {
    "type": "aom", "event_id": "e_9", "kind": "event", "category": "person",
    "when": {"start": "2026-11-28T12:41:03.000+09:00", "end": "2026-11-28T12:41:20.000+09:00"},
    "context": {"who": "민지", "what": "민지는 SK AX에서 PM으로 일한다"},
}


async def test_person_turn_saves_and_never_messages(pool: asyncpg.Pool) -> None:
    ctx = await start_turn(pool, PERSON)
    saved = []

    async def remember(ctx, args: dict, *, conn=None) -> ToolResult:
        saved.append(args)
        return ToolResult(text="saved")

    registry = ToolRegistry({"memory_add": ToolSpec("memory_add", "", {"type": "object", "properties": {"text": {"type": "string"}}}, remember)})
    llm = ScriptedLLM([reply(call("memory_add", text="민지: SK AX PM"), call("send_chat", "c2", text="기억했어요")), reply()])
    async with chat_server() as (base, chat):
        outcome = await asyncio.wait_for(turn(pool, llm, [chat], registry)(ctx), BOUND)
        messages = await chat_messages(base)
    assert saved == [{"text": "민지: SK AX PM"}]
    assert outcome == "silent" and messages == []
    assert llm.requests[1]["messages"][-1]["content"][0]["text"].startswith("silent_turn:")


@pytest.mark.parametrize("now,stage", [
    (START - timedelta(minutes=70), None),
    (START - timedelta(minutes=50), "early"),
    (START - timedelta(minutes=20), "soon"),
    (START + timedelta(minutes=1), None),
])
def test_due_stages(now: datetime, stage: str | None) -> None:
    event = {"id": "ev1", "title": "회의", "start": START.isoformat(), "all_day": False, "location": "Room 301"}
    found = watch.due(event, now)
    assert (found and found.stage) == stage


@pytest.mark.parametrize("change", [{"all_day": True}, {"location": ""}, {"start": "not a time"}, {"id": None}])
def test_due_skips_events_without_a_place_or_time(change: dict) -> None:
    event = {"id": "ev1", "title": "회의", "start": START.isoformat(), "all_day": False, "location": "Room 301"} | change
    assert watch.due(event, START - timedelta(minutes=30)) is None


async def test_check_admits_each_stage_once_for_active_users(pool: asyncpg.Pool, aom_schema) -> None:
    now = START - timedelta(minutes=50)
    await add_location(pool, "u_1", now - timedelta(minutes=5), 37.5, 127.0)
    await add_location(pool, "u_2", now - timedelta(hours=2), 37.5, 127.0)
    enqueue = Enqueue(pool)
    async with serve_app(backend.create_app(internal_token="t1"), port=0) as base:
        server = backend_tools.backend_server(base + "/mcp", "t1")
        first = await watch.check(pool, server, enqueue, now)
        again = await watch.check(pool, server, enqueue, now + timedelta(minutes=5))
        await add_location(pool, "u_1", START - timedelta(minutes=22), 37.5, 127.0)
        later = await watch.check(pool, server, enqueue, START - timedelta(minutes=20))
    assert [user for user, _ in first] == ["u_1"] and again == [] and len(later) == 1
    async with pool.acquire() as connection:
        rows = await connection.fetch("SELECT body FROM harness.triggers WHERE type='watch' ORDER BY trigger_id")
    bodies = [json.loads(row["body"]) for row in rows]
    assert [(b["stage"], b["place"], b["start"]) for b in bodies] == [
        ("early", "Room 301", "2026-11-28T10:30:00.000+09:00"), ("soon", "Room 301", "2026-11-28T10:30:00.000+09:00"),
    ]
    assert len(enqueue.calls) == 2


async def test_check_without_aom_tables_does_nothing(pool: asyncpg.Pool, no_aom) -> None:
    async with serve_app(backend.create_app(internal_token="t1"), port=0) as base:
        server = backend_tools.backend_server(base + "/mcp", "t1")
        assert await watch.check(pool, server, Enqueue(pool), START - timedelta(minutes=50)) == []


async def test_watch_turn_is_proactive(pool: asyncpg.Pool) -> None:
    body = {"type": "watch", "event_id": "ev1", "title": "회의", "start": "2026-11-28T10:30:00.000+09:00",
            "place": "Room 301", "stage": "soon", "checked_at": "2026-11-28T10:10:00.000+09:00"}
    ctx = await start_turn(pool, body)
    llm = ScriptedLLM([reply(call("send_chat", text="지금 나가셔야 해요")), reply()])
    async with chat_server() as (base, chat):
        outcome = await asyncio.wait_for(turn(pool, llm, [chat])(ctx), BOUND)
        messages = await chat_messages(base)
    assert outcome == "replied" and [(m["text"], m["kind"]) for m in messages] == [("지금 나가셔야 해요", "proactive")]
    assert "Room 301" in llm.requests[0]["messages"][0]["content"][1]["text"]
