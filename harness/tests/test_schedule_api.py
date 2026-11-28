"""Public schedule API: access_token auth via /api/me, tenant isolation, toggle and delete."""

import asyncio
import os
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

from harness import schedule_api, store
from harness.app import create_app, run_turn_silent
from harness.config import Settings
from harness.domain import KST
from harness.fakes import backend
from harness.fakes.runtime import serve_app

URL = os.environ.get("HARNESS_TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5434/harness_test")
PATH = "/harness/v1/schedules"
NOW = datetime(2026, 11, 28, 12, 41, 30, tzinfo=KST)  # Saturday
U1 = {"Authorization": "Bearer token-u_1"}
U2 = {"Authorization": "Bearer token-u_2"}
ITEM_KEYS = {"schedule_id", "title", "repeat", "next_at", "enabled", "created_at"}


@asynccontextmanager
async def harness(backend_url: str | None, *, internal_token: str | None = None) -> AsyncIterator[tuple[httpx.AsyncClient, FastAPI]]:
    app = create_app(
        Settings(database_url=URL, llm_provider="scripted", backend_url=backend_url, internal_token=internal_token),
        run_turn=run_turn_silent,
    )
    app.include_router(schedule_api.router)
    app.state.clock = lambda: NOW
    app.state.wakes = 0

    def wake() -> None:
        app.state.wakes += 1

    app.state.wake_scheduler = wake
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield client, app


@asynccontextmanager
async def fake_backend(**options: object) -> AsyncIterator[str]:
    async with serve_app(backend.create_app(**options)) as url:
        yield url


@asynccontextmanager
async def me_backend(handler: Callable) -> AsyncIterator[str]:
    async with serve_app(Starlette(routes=[Route("/api/me", handler)])) as url:
        yield url


async def add(pool: asyncpg.Pool, user_id: str, next_at: datetime, *, repeat: str = "daily", title: str = "t") -> str:
    async with pool.acquire() as connection:
        row = await store.create_schedule(connection, user_id, title, "task", repeat, next_at)
    return row["schedule_id"]


async def row_of(pool: asyncpg.Pool, schedule_id: str) -> asyncpg.Record | None:
    async with pool.acquire() as connection:
        return await connection.fetchrow("SELECT * FROM harness.schedules WHERE schedule_id=$1", schedule_id)


def assert_harness_error(response: httpx.Response, status: int) -> None:
    assert response.status_code == status, response.text
    body = response.json()
    assert body["service"] == "harness" and isinstance(body["detail"], str) and body["detail"]


async def test_list_sorted_by_next_at(pool: asyncpg.Pool) -> None:
    late = await add(pool, "u_1", NOW + timedelta(days=2), title="late")
    soon = await add(pool, "u_1", NOW + timedelta(hours=1), repeat="once", title="soon")
    middle = await add(pool, "u_1", NOW + timedelta(days=1), repeat="weekly", title="middle")
    await add(pool, "u_2", NOW + timedelta(minutes=5), title="other user")
    async with fake_backend() as url, harness(url) as (client, _):
        response = await client.get(PATH, headers=U1)
        other = await client.get(PATH, headers={"Authorization": "Bearer token-u_3"})
    assert response.status_code == 200
    schedules = response.json()["schedules"]
    assert [item["schedule_id"] for item in schedules] == [soon, middle, late]
    assert all(set(item) == ITEM_KEYS for item in schedules)
    assert schedules[0]["next_at"] == "2026-11-28T13:41:30.000+09:00"
    assert other.json() == {"schedules": []}


async def test_patch_disable_returns_item(pool: asyncpg.Pool) -> None:
    schedule_id = await add(pool, "u_1", NOW + timedelta(hours=1))
    async with fake_backend() as url, harness(url) as (client, app):
        response = await client.patch(f"{PATH}/{schedule_id}", headers=U1, json={"enabled": False})
        wakes = app.state.wakes
    assert response.status_code == 200
    item = response.json()
    assert set(item) == ITEM_KEYS
    assert item["schedule_id"] == schedule_id and item["enabled"] is False
    assert item["next_at"] == "2026-11-28T13:41:30.000+09:00"
    assert (await row_of(pool, schedule_id))["enabled"] is False
    assert wakes == 1


async def test_reenable_repeating_with_past_next_at_moves_to_future(pool: asyncpg.Pool) -> None:
    daily = await add(pool, "u_1", datetime(2026, 11, 25, 7, 0, tzinfo=KST))
    weekdays = await add(pool, "u_1", datetime(2026, 11, 27, 7, 0, tzinfo=KST), repeat="weekdays")
    once = await add(pool, "u_1", datetime(2026, 11, 28, 7, 0, tzinfo=KST), repeat="once")
    async with pool.acquire() as connection:
        await connection.execute("UPDATE harness.schedules SET enabled=false")
    async with fake_backend() as url, harness(url) as (client, _):
        moved = [
            (await client.patch(f"{PATH}/{schedule_id}", headers=U1, json={"enabled": True})).json()
            for schedule_id in (daily, weekdays, once)
        ]
    assert [item["enabled"] for item in moved] == [True, True, True]
    assert [item["next_at"] for item in moved] == [
        "2026-11-29T07:00:00.000+09:00",  # daily: next 07:00 after now
        "2026-11-30T07:00:00.000+09:00",  # weekdays: Saturday -> Monday
        "2026-11-28T07:00:00.000+09:00",  # once: unchanged
    ]


@pytest.mark.parametrize("body", [
    b"", b"not json", b"[true]", b"{}", b'{"enabled": "false"}', b'{"enabled": 1}', b'{"enabled": null}',
    b'{"enabled": true, "next_at": "2030-01-01T00:00:00+09:00"}',
])
async def test_patch_malformed_body_422(pool: asyncpg.Pool, body: bytes) -> None:
    schedule_id = await add(pool, "u_1", NOW + timedelta(hours=1))
    async with fake_backend() as url, harness(url) as (client, _):
        response = await client.patch(
            f"{PATH}/{schedule_id}", headers={**U1, "Content-Type": "application/json"}, content=body,
        )
    assert_harness_error(response, 422)
    assert (await row_of(pool, schedule_id))["enabled"] is True


@pytest.mark.parametrize("schedule_id", ["abc", "s_0", "s_01", "s_1'", "s_1%00", "s_%EC%98%88", "s_" + "9" * 20, "S_1"])
async def test_odd_schedule_id_404(pool: asyncpg.Pool, schedule_id: str) -> None:
    await add(pool, "u_1", NOW + timedelta(hours=1))
    async with fake_backend() as url, harness(url) as (client, _):
        patched = await client.patch(f"{PATH}/{schedule_id}", headers=U1, json={"enabled": False})
        deleted = await client.delete(f"{PATH}/{schedule_id}", headers=U1)
    assert_harness_error(patched, 404)
    assert_harness_error(deleted, 404)


async def test_delete_returns_204(pool: asyncpg.Pool) -> None:
    schedule_id = await add(pool, "u_1", NOW + timedelta(hours=1))
    async with fake_backend() as url, harness(url) as (client, app):
        response = await client.delete(f"{PATH}/{schedule_id}", headers=U1)
        again = await client.delete(f"{PATH}/{schedule_id}", headers=U1)
        wakes = app.state.wakes
    assert response.status_code == 204 and response.content == b""
    assert await row_of(pool, schedule_id) is None
    assert_harness_error(again, 404)
    assert wakes == 1


@pytest.mark.parametrize("headers", [
    {}, {"Authorization": "Basic dTE6cHc="}, {"Authorization": "Bearer "}, {"Authorization": "token-u_1"},
])
async def test_no_token_401(pool: asyncpg.Pool, headers: dict) -> None:
    async with fake_backend() as url, harness(url) as (client, _):
        responses = [
            await client.get(PATH, headers=headers),
            await client.patch(f"{PATH}/s_1", headers=headers, json={"enabled": False}),
            await client.delete(f"{PATH}/s_1", headers=headers),
        ]
    for response in responses:
        assert_harness_error(response, 401)
        assert response.headers["www-authenticate"] == "Bearer"


async def test_backend_rejects_token_401(pool: asyncpg.Pool) -> None:
    async with fake_backend() as url, harness(url) as (client, _):
        response = await client.get(PATH, headers={"Authorization": "Bearer forged"})
    assert_harness_error(response, 401)


async def test_x_user_id_header_is_ignored(pool: asyncpg.Pool) -> None:
    mine = await add(pool, "u_1", NOW + timedelta(hours=1))
    await add(pool, "u_2", NOW + timedelta(hours=1))
    async with fake_backend() as url, harness(url) as (client, _):
        header_only = await client.get(PATH, headers={"X-User-Id": "u_1"})
        both = await client.get(PATH, headers={**U1, "X-User-Id": "u_2"})
    assert_harness_error(header_only, 401)
    assert [item["schedule_id"] for item in both.json()["schedules"]] == [mine]


async def test_cloudfront_request_is_served(pool: asyncpg.Pool) -> None:
    mine = await add(pool, "u_1", NOW + timedelta(hours=1))
    async with fake_backend() as url, harness(url) as (client, _):
        response = await client.get(PATH, headers={**U1, "X-Amz-Cf-Id": "abc=="})
    assert [item["schedule_id"] for item in response.json()["schedules"]] == [mine]


async def test_other_users_schedule_404(pool: asyncpg.Pool) -> None:
    theirs = await add(pool, "u_1", NOW + timedelta(hours=1))
    async with fake_backend() as url, harness(url) as (client, app):
        patched = await client.patch(f"{PATH}/{theirs}", headers=U2, json={"enabled": False})
        deleted = await client.delete(f"{PATH}/{theirs}", headers=U2)
        listed = await client.get(PATH, headers=U2)
        wakes = app.state.wakes
    assert_harness_error(patched, 404)
    assert_harness_error(deleted, 404)
    assert listed.json() == {"schedules": []}
    row = await row_of(pool, theirs)
    assert row is not None and row["enabled"] is True
    assert wakes == 0


async def test_backend_down_503(pool: asyncpg.Pool) -> None:
    with socket.socket() as closed:  # bound, never listening: connections are refused
        closed.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{closed.getsockname()[1]}"
        async with harness(url) as (client, _):
            response = await client.get(PATH, headers=U1)
    assert_harness_error(response, 503)


async def test_backend_not_configured_503(pool: asyncpg.Pool) -> None:
    async with harness(None) as (client, _):
        response = await client.get(PATH, headers=U1)
    assert_harness_error(response, 503)


async def test_backend_500_503(pool: asyncpg.Pool) -> None:
    async def broken(request: Request) -> PlainTextResponse:
        return PlainTextResponse("boom", status_code=500)

    async with me_backend(broken) as url, harness(url) as (client, _):
        response = await client.get(PATH, headers=U1)
    assert_harness_error(response, 503)


async def test_backend_hangs_503_within_timeout(pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(schedule_api, "BACKEND_TIMEOUT_S", 0.2)
    entered, release = asyncio.Event(), asyncio.Event()

    async def hung(request: Request) -> JSONResponse:
        entered.set()
        await release.wait()
        return JSONResponse({"user_id": "u_1"})

    async with me_backend(hung) as url, harness(url) as (client, _):
        try:
            response = await asyncio.wait_for(client.get(PATH, headers=U1), timeout=5)
        finally:
            release.set()
    assert entered.is_set()
    assert_harness_error(response, 503)


@pytest.mark.parametrize("body", [{"user_id": "u_01"}, {"user_id": "1"}, {"user_id": 1}, {"name": "x"}, ["u_1"]])
async def test_backend_bad_user_id_401(pool: asyncpg.Pool, body: object) -> None:
    async def odd(request: Request) -> JSONResponse:
        return JSONResponse(body)

    await add(pool, "u_1", NOW + timedelta(hours=1))
    async with me_backend(odd) as url, harness(url) as (client, _):
        response = await client.get(PATH, headers=U1)
    assert_harness_error(response, 401)


@pytest.mark.parametrize("internal_token", [None, "t1"])
async def test_me_request_headers(pool: asyncpg.Pool, internal_token: str | None) -> None:
    seen: list[dict] = []

    async def record(request: Request) -> JSONResponse:
        seen.append({"method": request.method, **{k: request.headers.getlist(k) for k in
                     ("authorization", "x-internal-token", "x-user-id")}})
        return JSONResponse({"user_id": "u_1"})

    async with me_backend(record) as url, harness(url + "/", internal_token=internal_token) as (client, _):
        response = await client.get(PATH, headers={**U1, "X-User-Id": "u_2"})
    assert response.status_code == 200
    assert seen == [{
        "method": "GET", "authorization": ["Bearer token-u_1"],
        "x-internal-token": [internal_token] if internal_token else [], "x-user-id": [],
    }]


async def test_latest_route_for_the_map(pool: asyncpg.Pool) -> None:
    route = {"at": "2026-11-28T12:40:00.000+09:00", "recommended": "o1",
             "options": [{"id": "o1", "label": "택시", "path": [[37.4979, 127.0276], [37.5088, 127.0631]]}]}
    async with fake_backend() as url, harness(url) as (client, _):
        none = await client.get("/harness/v1/route", headers=U1)
        async with pool.acquire() as connection:
            await store.save_route(connection, "u_1", NOW - timedelta(minutes=1), route)
            await store.save_route(connection, "u_2", NOW - timedelta(hours=7), route)
        mine = await client.get("/harness/v1/route", headers=U1)
        stale = await client.get("/harness/v1/route", headers=U2)
        anonymous = await client.get("/harness/v1/route")
    for response, status in ((none, 404), (stale, 404), (anonymous, 401)):
        assert_harness_error(response, status)
    assert mine.status_code == 200 and mine.json() == route


async def test_latest_stock_for_the_card(pool: asyncpg.Pool) -> None:
    points = [{"date": "2026-11-26", "close": 171500}, {"date": "2026-11-27", "close": 179500}]
    asked = []

    async def chart(code: str, now: datetime) -> list[dict]:
        asked.append((code, now))
        if code == "035720":
            raise httpx.ConnectError("down")
        return points

    async with fake_backend() as url, harness(url) as (client, app):
        app.state.stock_chart = chart
        none = await client.get("/harness/v1/stock", headers=U1)
        async with pool.acquire() as connection:
            await connection.execute("""INSERT INTO harness.stock_master (code,name,market) VALUES
                ('005930','삼성전자','KOSPI'), ('000660','SK하이닉스','KOSPI'), ('035720','카카오','KOSPI')""")
            await connection.execute("""INSERT INTO harness.stock_watches (user_id,code,name,trigger_id,seen_at) VALUES
                ('u_1','005930','삼성전자','t_1',$1), ('u_1','000660','SK하이닉스','t_2',$2), ('u_2','035720','카카오','t_3',$1)""",
                                     NOW - timedelta(minutes=5), NOW - timedelta(minutes=1))
        mine = await client.get("/harness/v1/stock", headers=U1)
        chart_down = await client.get("/harness/v1/stock", headers=U2)
        anonymous = await client.get("/harness/v1/stock")
    for response, status in ((none, 404), (anonymous, 401)):
        assert_harness_error(response, status)
    assert mine.status_code == 200 and mine.json() == {
        "code": "000660", "name": "SK하이닉스", "chart_url": "https://m.stock.naver.com/fchart/domestic/stock/000660",
        "at": "2026-11-28T12:40:30.000+09:00", "points": points}
    assert chart_down.status_code == 200 and chart_down.json()["points"] == []
    assert asked == [("000660", NOW), ("035720", NOW)]
