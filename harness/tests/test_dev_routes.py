"""`POST /harness/dev/tick` exists only with HARNESS_DEV_ROUTES=1 and runs the app's schedule clock tick."""

import os
from datetime import datetime, timedelta

import httpx2
import pytest

from harness import store
from harness.app import create_app, run_turn_silent
from harness.config import Settings
from harness.domain import KST, format_time
from harness.fakes.runtime import serve_app

URL = os.environ.get("HARNESS_TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5434/harness_test")


def app_with(monkeypatch: pytest.MonkeyPatch, dev_routes: str | None):
    if dev_routes is None:
        monkeypatch.delenv("HARNESS_DEV_ROUTES", raising=False)
    else:
        monkeypatch.setenv("HARNESS_DEV_ROUTES", dev_routes)
    return create_app(Settings(database_url=URL, llm_provider="scripted", chat_mcp_url=None, backend_mcp_url=None), run_turn=run_turn_silent)


@pytest.mark.parametrize("dev_routes", [None, "0", "true"])
async def test_tick_route_absent_by_default(pool, monkeypatch: pytest.MonkeyPatch, dev_routes: str | None) -> None:
    async with serve_app(app_with(monkeypatch, dev_routes)) as base, httpx2.AsyncClient(base_url=base, trust_env=False, timeout=5) as http:
        response = await http.post("/harness/dev/tick", params={"now": "2026-11-29T07:00:00.000+09:00"})
    assert response.status_code == 404


async def test_tick_route_fires_due_schedule_at_given_now(pool, monkeypatch: pytest.MonkeyPatch) -> None:
    # Given a schedule due tomorrow (the background clock, on the real time, leaves it alone).
    at = (datetime.now(KST) + timedelta(days=1)).replace(microsecond=0)
    async with pool.acquire() as connection:
        row = await store.create_schedule(connection, "u_1", "wake", "say good morning", "once", at)
    async with serve_app(app_with(monkeypatch, "1")) as base, httpx2.AsyncClient(base_url=base, trust_env=False, timeout=5) as http:
        # When the dev route ticks just before, then at the scheduled time, then again.
        early = await http.post("/harness/dev/tick", params={"now": format_time(at - timedelta(seconds=1))})
        due = await http.post("/harness/dev/tick", params={"now": format_time(at)})
        again = await http.post("/harness/dev/tick", params={"now": format_time(at)})
    # Then only the tick at the scheduled time fires it, once, as a schedule trigger for that time.
    assert (early.status_code, due.status_code, again.status_code) == (200, 200, 200)
    assert early.json()["fired"] == [] and again.json()["fired"] == []
    [fired] = due.json()["fired"]
    assert fired["user_id"] == "u_1"
    async with pool.acquire() as connection:
        trigger = await connection.fetchrow("SELECT type, body->>'schedule_id' AS sid, body->>'fired_at' AS fired_at FROM harness.triggers WHERE trigger_id=$1", fired["trigger_id"])
    assert (trigger["type"], trigger["sid"], trigger["fired_at"]) == ("schedule", row["schedule_id"], format_time(at))


async def test_tick_route_rejects_time_without_offset(pool, monkeypatch: pytest.MonkeyPatch) -> None:
    async with serve_app(app_with(monkeypatch, "1")) as base, httpx2.AsyncClient(base_url=base, trust_env=False, timeout=5) as http:
        naive = await http.post("/harness/dev/tick", params={"now": "2026-11-29T07:00:00"})
        missing = await http.post("/harness/dev/tick")
    assert (naive.status_code, missing.status_code) == (422, 422)
