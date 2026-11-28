"""Trigger entry: header rules, body validation, durable admission, dedupe."""

import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import asyncpg
import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from harness import store
from harness.app import create_app
from harness.config import Settings

URL = os.environ.get(
    "HARNESS_TEST_DATABASE_URL",
    "postgresql://postgres:postgres@localhost:5434/harness_test",
)
PATH = "/harness/v1/triggers"
TOKEN = "test-internal-token"
AUTH = {"X-Internal-Token": TOKEN}
USER = {"X-User-Id": "u_1", **AUTH}

CHAT = {"type": "chat", "message_id": 128, "text": "hi", "at": "2026-11-28T12:40:58.200+09:00"}
AOM = {
    "type": "aom",
    "event_id": "e_5521",
    "kind": "event",
    "category": "schedule",
    "when": {"start": "2026-11-28T12:41:03.000+09:00", "end": "2026-11-28T12:41:20.000+09:00"},
    "context": {"who": "friend", "what": "asked about tomorrow"},
    "prompt": "check tomorrow",
}
SCHEDULE = {"type": "schedule", "schedule_id": "s_12", "fired_at": "2026-11-29T07:00:00.000+09:00"}


@dataclass
class Enqueue:
    """Records calls and whether a separate connection already saw the row."""

    pool: asyncpg.Pool
    calls: list[tuple[str, str, bool]] = field(default_factory=list)

    async def __call__(self, user_id: str, trigger_id: str) -> None:
        async with self.pool.acquire() as connection:
            committed = await connection.fetchval(
                "SELECT count(*) = 1 FROM harness.triggers WHERE user_id=$1 AND trigger_id=$2",
                user_id, trigger_id,
            )
        self.calls.append((user_id, trigger_id, committed))


@asynccontextmanager
async def started(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client


def make_app(database_url: str = URL, internal_token: str | None = TOKEN) -> FastAPI:
    return create_app(Settings(database_url=database_url, llm_provider="scripted", internal_token=internal_token))


@pytest_asyncio.fixture
async def harness(pool: asyncpg.Pool) -> AsyncIterator[tuple[httpx.AsyncClient, Enqueue, FastAPI]]:
    app = make_app()
    enqueue = Enqueue(pool)
    app.state.enqueue = enqueue
    async with started(app) as client:
        yield client, enqueue, app


async def stored(pool: asyncpg.Pool, trigger_id: str) -> asyncpg.Record:
    async with pool.acquire() as connection:
        return await connection.fetchrow(
            "SELECT * FROM harness.triggers WHERE trigger_id=$1", trigger_id
        )


async def count_triggers(pool: asyncpg.Pool) -> int:
    async with pool.acquire() as connection:
        return await connection.fetchval("SELECT count(*) FROM harness.triggers")


def assert_error(response: httpx.Response, status: int) -> None:
    assert response.status_code == status, response.text
    assert isinstance(response.json()["detail"], str)


async def test_chat_trigger_202(harness, pool) -> None:
    client, enqueue, _ = harness
    response = await client.post(PATH, headers=USER, json=CHAT)
    assert response.status_code == 202
    body = response.json()
    assert body["duplicate"] is False
    assert body["trigger_id"].startswith("t_")
    row = await stored(pool, body["trigger_id"])
    assert (row["user_id"], row["type"], row["source_key"]) == ("u_1", "chat", "128")
    assert json.loads(row["body"]) == CHAT
    assert row["outcome"] is None
    assert enqueue.calls == [("u_1", body["trigger_id"], True)]


async def test_aom_trigger_202_keeps_unknown_fields(harness, pool) -> None:
    client, _, _ = harness
    payload = {**AOM, "future_field": {"nested": [1, 2, None]}, "blob": "x" * 1_000_000}
    response = await client.post(PATH, headers=USER, json=payload)
    assert response.status_code == 202
    row = await stored(pool, response.json()["trigger_id"])
    assert (row["type"], row["source_key"]) == ("aom", "e_5521")
    assert json.loads(row["body"]) == payload


async def test_schedule_source_key_is_id_and_canonical_fired_at(harness, pool) -> None:
    client, _, _ = harness
    first = await client.post(PATH, headers=USER, json=SCHEDULE)
    assert first.status_code == 202
    row = await stored(pool, first.json()["trigger_id"])
    assert row["source_key"] == "s_12|2026-11-29T07:00:00.000+09:00"
    # The same instant written in UTC is the same firing.
    same = await client.post(PATH, headers=USER, json={**SCHEDULE, "fired_at": "2026-11-28T22:00:00Z"})
    assert same.status_code == 200
    assert same.json() == {"trigger_id": first.json()["trigger_id"], "duplicate": True}


async def test_duplicate_returns_200_and_first_id(harness, pool) -> None:
    client, enqueue, _ = harness
    first = await client.post(PATH, headers=USER, json=CHAT)
    second = await client.post(PATH, headers=USER, json={**CHAT, "text": "changed"})
    assert first.status_code == 202
    assert second.status_code == 200
    trigger_id = first.json()["trigger_id"]
    assert second.json() == {"trigger_id": trigger_id, "duplicate": True}
    assert await count_triggers(pool) == 1
    assert json.loads((await stored(pool, trigger_id))["body"])["text"] == "hi"
    # Not finished yet, so the duplicate is handed to the (idempotent) queue again.
    assert enqueue.calls == [("u_1", trigger_id, True), ("u_1", trigger_id, True)]


async def test_finished_duplicate_is_not_reenqueued(harness, pool) -> None:
    client, enqueue, _ = harness
    trigger_id = (await client.post(PATH, headers=USER, json=CHAT)).json()["trigger_id"]
    async with pool.acquire() as connection:
        run_id = await store.open_run(connection, "u_1", [trigger_id])
        assert await store.finish_run(connection, "u_1", run_id, "replied")
    again = await client.post(PATH, headers=USER, json=CHAT)
    assert again.status_code == 200
    assert again.json() == {"trigger_id": trigger_id, "duplicate": True}
    assert enqueue.calls == [("u_1", trigger_id, True)]


async def test_same_message_id_other_user_is_new(harness) -> None:
    client, enqueue, _ = harness
    first = await client.post(PATH, headers=USER, json=CHAT)
    other = await client.post(PATH, headers={"X-User-Id": "u_2", **AUTH}, json=CHAT)
    assert (first.status_code, other.status_code) == (202, 202)
    assert first.json()["trigger_id"] != other.json()["trigger_id"]
    assert [call[0] for call in enqueue.calls] == ["u_1", "u_2"]


async def test_duplicate_after_app_restart_returns_first_id(pool) -> None:
    first_app = make_app()
    first_app.state.enqueue = Enqueue(pool)
    async with started(first_app) as client:
        first = await client.post(PATH, headers=USER, json=CHAT)
    assert first.status_code == 202
    second_app = make_app()
    enqueue = Enqueue(pool)
    second_app.state.enqueue = enqueue
    async with started(second_app) as client:
        again = await client.post(PATH, headers=USER, json=CHAT)
    assert again.status_code == 200
    assert again.json() == {"trigger_id": first.json()["trigger_id"], "duplicate": True}
    assert enqueue.calls == [("u_1", first.json()["trigger_id"], True)]


async def test_missing_user_header_400(harness, pool) -> None:
    client, enqueue, _ = harness
    assert_error(await client.post(PATH, headers=AUTH, json=CHAT), 400)
    assert await count_triggers(pool) == 0
    assert enqueue.calls == []


@pytest.mark.parametrize(
    "user_id",
    ["", "u_", "u_0", "u_01", "1", "U_1", "u_1x", "u_-1", "x_1", "u_" + "1" * 20, "u_1,u_2"],
)
async def test_bad_user_id_400(harness, pool, user_id) -> None:
    client, enqueue, _ = harness
    assert_error(await client.post(PATH, headers={"X-User-Id": user_id, **AUTH}, json=CHAT), 400)
    assert await count_triggers(pool) == 0
    assert enqueue.calls == []


async def test_longest_user_id_is_accepted(harness) -> None:
    client, _, _ = harness
    response = await client.post(PATH, headers={"X-User-Id": "u_" + "9" * 19, **AUTH}, json=CHAT)
    assert response.status_code == 202


@pytest.mark.parametrize("headers", [{**USER, "X-Amz-Cf-Id": "x"}, {"X-Amz-Cf-Id": "x"}])
async def test_public_request_404(harness, pool, headers) -> None:
    client, enqueue, _ = harness
    assert_error(await client.post(PATH, headers=headers, json=CHAT), 404)
    assert await count_triggers(pool) == 0
    assert enqueue.calls == []


async def test_trigger_accepts_internal_token(harness, pool) -> None:
    client, enqueue, _ = harness
    response = await client.post(PATH, headers=USER, json=CHAT)
    assert response.status_code == 202, response.text
    assert await count_triggers(pool) == 1
    assert [call[0] for call in enqueue.calls] == ["u_1"]


@pytest.mark.parametrize(
    "headers",
    [
        [("X-User-Id", "u_1")],
        [("X-User-Id", "u_1"), ("X-Internal-Token", "wrong")],
        [("X-User-Id", "u_1"), ("X-Internal-Token", "")],
        [("X-User-Id", "u_1"), ("X-Internal-Token", TOKEN + "x")],
        [("X-User-Id", "u_1"), ("X-Internal-Token", TOKEN), ("X-Internal-Token", TOKEN)],
        [("X-User-Id", "u_1"), ("X-Internal-Token", "wrong"), ("X-Internal-Token", TOKEN)],
        [],
        [("X-User-Id", "not-a-user")],
    ],
)
async def test_trigger_rejects_missing_token(harness, pool, headers) -> None:
    client, enqueue, _ = harness
    response = await client.post(PATH, headers=headers, json=CHAT)
    assert_error(response, 401)
    assert response.json()["detail"] == "internal token required"
    assert await count_triggers(pool) == 0
    assert enqueue.calls == []


@pytest.mark.parametrize("configured", [None, ""])
@pytest.mark.parametrize("headers", [{"X-User-Id": "u_1"}, {"X-User-Id": "u_1", "X-Internal-Token": ""}, USER])
async def test_trigger_rejects_when_unconfigured(pool, configured, headers) -> None:
    app = make_app(internal_token=configured)
    enqueue = Enqueue(pool)
    app.state.enqueue = enqueue
    async with started(app) as client:
        response = await client.post(PATH, headers=headers, json=CHAT)
    assert_error(response, 401)
    assert await count_triggers(pool) == 0
    assert enqueue.calls == []


@pytest.mark.parametrize(
    "payload", [{"type": "email", "text": "x"}, {"text": "x"}, {"type": 1}, {"type": None}, {"type": "Chat"}]
)
async def test_unknown_type_422(harness, pool, payload) -> None:
    client, _, _ = harness
    assert_error(await client.post(PATH, headers=USER, json=payload), 422)
    assert await count_triggers(pool) == 0


@pytest.mark.parametrize("content", [b"[]", b'"chat"', b"1", b"null", b"{bad", b"", b"\xff"])
async def test_non_object_body_422(harness, pool, content) -> None:
    client, enqueue, _ = harness
    response = await client.post(
        PATH, headers={**USER, "Content-Type": "application/json"}, content=content
    )
    assert_error(response, 422)
    assert await count_triggers(pool) == 0
    assert enqueue.calls == []


def without(payload: dict, *path: str) -> dict:
    copy = json.loads(json.dumps(payload))
    target = copy
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return copy


@pytest.mark.parametrize(
    "payload",
    [
        without(CHAT, "message_id"), without(CHAT, "text"), without(CHAT, "at"),
        without(AOM, "event_id"), without(AOM, "kind"), without(AOM, "when"),
        without(AOM, "when", "start"), without(AOM, "when", "end"), without(AOM, "context"),
        without(SCHEDULE, "schedule_id"), without(SCHEDULE, "fired_at"),
        {**CHAT, "text": None}, {**AOM, "context": None},
    ],
)
async def test_missing_required_field_422(harness, pool, payload) -> None:
    client, _, _ = harness
    assert_error(await client.post(PATH, headers=USER, json=payload), 422)
    assert await count_triggers(pool) == 0


@pytest.mark.parametrize(
    "payload",
    [
        {**CHAT, "message_id": "128"}, {**CHAT, "message_id": True}, {**CHAT, "message_id": 1.5},
        {**CHAT, "text": 5}, {**CHAT, "at": "yesterday"}, {**CHAT, "at": "2026-11-28T12:40:58"},
        {**CHAT, "at": 1764301258}, {**CHAT, "source": "voice"}, {**CHAT, "reply_to": "129"},
        {**AOM, "event_id": 5521}, {**AOM, "kind": "other"}, {**AOM, "when": "now"},
        {**AOM, "context": "text"}, {**AOM, "when": {**AOM["when"], "end": "later"}},
        {**SCHEDULE, "schedule_id": 12}, {**SCHEDULE, "fired_at": "tomorrow"},
    ],
)
async def test_wrong_field_type_422(harness, pool, payload) -> None:
    client, _, _ = harness
    response = await client.post(PATH, headers=USER, json={**payload, "blob": "y" * 100_000})
    assert_error(response, 422)
    assert len(response.content) < 10_000  # the input is not echoed back
    assert await count_triggers(pool) == 0


async def test_null_optional_fields_are_accepted(harness) -> None:
    client, _, _ = harness
    chat = await client.post(PATH, headers=USER, json={**CHAT, "source": None, "reply_to": None})
    aom = await client.post(PATH, headers=USER, json={**AOM, "category": None, "prompt": None})
    assert (chat.status_code, aom.status_code) == (202, 202)


async def test_db_down_503(pool) -> None:
    app = make_app("postgresql://postgres:postgres@localhost:1/x")
    enqueue = Enqueue(pool)
    app.state.enqueue = enqueue
    async with started(app) as client:
        response = await client.post(PATH, headers=USER, json=CHAT)
    assert_error(response, 503)
    assert enqueue.calls == []


async def test_db_lost_after_startup_503(harness) -> None:
    client, enqueue, app = harness
    await app.state.pool.close()
    assert_error(await client.post(PATH, headers=USER, json=CHAT), 503)
    assert enqueue.calls == []


async def test_recovery_unfinished_503(harness, pool) -> None:
    client, enqueue, app = harness
    app.state.recovery_complete = False
    assert_error(await client.post(PATH, headers=USER, json=CHAT), 503)
    assert await count_triggers(pool) == 0
    assert enqueue.calls == []


async def test_row_is_committed_before_enqueue(harness) -> None:
    client, enqueue, _ = harness
    response = await client.post(PATH, headers=USER, json=CHAT)
    assert response.status_code == 202
    # Enqueue looked from a separate connection and already saw the row.
    assert enqueue.calls == [("u_1", response.json()["trigger_id"], True)]


@pytest.mark.parametrize(
    "content",
    [
        b'{"type":"aom","event_id":"e_1","kind":"event","when":{"start":"2026-11-28T12:41:03.000+09:00",'
        b'"end":"2026-11-28T12:41:20.000+09:00"},"context":{"score":NaN}}',
        b'{"type":"chat","message_id":1,"text":"hi","at":"2026-11-28T12:40:58.200+09:00","x":Infinity}',
        b'{"type":"chat","message_id":1,"text":"hi","at":"2026-11-28T12:40:58.200+09:00","x":[-Infinity]}',
        b'{"type":"chat","message_id":1,"text":"hi","at":"2026-11-28T12:40:58.200+09:00","x":1e999}',
    ],
)
async def test_nan_body_422(harness, pool, content) -> None:
    client, enqueue, _ = harness
    response = await client.post(
        PATH, headers={**USER, "Content-Type": "application/json"}, content=content
    )
    assert_error(response, 422)
    assert await count_triggers(pool) == 0
    assert enqueue.calls == []


@pytest.mark.parametrize(
    "payload",
    [
        {**CHAT, "text": "a\u0000b"},
        {**AOM, "context": {"detail": ["ok", "\u0000"]}},
        {**CHAT, "extra\u0000key": 1},
        {**SCHEDULE, "schedule_id": "s_\u00001"},
    ],
)
async def test_nul_character_422(harness, pool, payload) -> None:
    client, enqueue, _ = harness
    assert_error(await client.post(PATH, headers=USER, json=payload), 422)
    assert await count_triggers(pool) == 0
    assert enqueue.calls == []


async def test_storage_data_error_is_422(harness, pool, monkeypatch) -> None:
    client, enqueue, _ = harness

    async def reject(*args: object) -> None:
        raise asyncpg.DataError("unsupported Unicode escape sequence")

    monkeypatch.setattr(store, "admit_trigger", reject)
    assert_error(await client.post(PATH, headers=USER, json=CHAT), 422)
    assert await count_triggers(pool) == 0
    assert enqueue.calls == []


@pytest.mark.parametrize("values", [("u_1", "u_2"), ("u_1", "u_1")])
async def test_duplicate_user_header_400(harness, pool, values) -> None:
    client, enqueue, _ = harness
    headers = [("X-User-Id", value) for value in values] + list(AUTH.items())
    assert_error(await client.post(PATH, headers=headers, json=CHAT), 400)
    assert await count_triggers(pool) == 0
    assert enqueue.calls == []


async def test_default_app_enqueues_into_real_queue_and_answers_202(pool) -> None:
    async with started(make_app()) as client:
        response = await client.post(PATH, headers=USER, json=CHAT)
    assert response.status_code == 202
