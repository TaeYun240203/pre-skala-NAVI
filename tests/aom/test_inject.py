import json

import pytest
from fastapi.testclient import TestClient

from aom import detect, routes
from main import app

URL = "/aom/v1/inject"


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("AOM_WS_TOKEN", "test-token")


def change(**over):
    out = {k: "" for k in detect.SCHEMA["properties"]}
    out.update(call=False, kind="none", category="other", evidence=[])
    out.update(over)
    return out


def body():
    return {
        "user_id": "u_1",
        "user_name": "김민수",
        "location": {"at": "2026-11-28T12:40:00+09:00", "lat": 37.5665, "lng": 126.978},
        "sentences": [
            {"speaker": "1", "text": "다음 주 목요일은 휴강입니다", "start": "2026-11-28T12:40:01+09:00",
             "end": "2026-11-28T12:40:03+09:00"},
            {"speaker": "2", "text": "네.", "start": "2026-11-28T12:40:04+09:00", "end": "2026-11-28T12:40:05+09:00"},
            {"speaker": "2", "text": "그날 뭐 하지", "start": "2026-11-28T12:40:06+09:00",
             "end": "2026-11-28T12:40:07+09:00"},
        ],
    }


@pytest.mark.parametrize("headers", [{}, {"X-AOM-Token": "wrong"}])
def test_inject_requires_token(headers):
    r = TestClient(app).post(URL, json=body(), headers=headers)
    assert r.status_code == 401


def test_inject_no_server_token(monkeypatch):
    monkeypatch.delenv("AOM_WS_TOKEN")
    r = TestClient(app).post(URL, json=body(), headers={"X-AOM-Token": ""})
    assert r.status_code == 401


def test_inject_returns_changes(monkeypatch, query, harness):
    inputs = []
    replies = [change(call=True, kind="event", category="schedule", what="12월 3일(목) 휴강", evidence=[1]), change()]

    async def fake(user_input):
        inputs.append(user_input)
        return replies.pop(0)

    monkeypatch.setattr(detect, "ask", fake)
    r = TestClient(app).post(URL, json=body(), headers={"X-AOM-Token": "test-token"})
    assert r.status_code == 200
    out = r.json()
    assert len(inputs) == 2  # "네."는 거르개에서 빠짐
    assert "김민수" in inputs[0] and "37.5665" in inputs[0]
    [c] = out["changes"]
    assert (c["after"], c["category"], c["what"]) == (1, "schedule", "12월 3일(목) 휴강")
    assert (c["when_start"], c["when_end"]) == ("2026-11-28T12:40:01+09:00", "2026-11-28T12:40:03+09:00")
    assert isinstance(c["ms"], int)
    assert out["failures"] == 0
    assert c["called"] is True and c["event_id"].startswith("e_")
    assert set(c["stage_ms"]) == {"stt", "detect", "gate", "save", "trigger"}
    [req] = harness.requests  # 저장 뒤 한 번 보낸다 (A-2 3.1)
    sent = json.loads(req.content)
    assert req.headers["X-User-Id"] == "u_1" and sent["event_id"] == c["event_id"]
    assert sent["location"] == {"lat": 37.5665, "lng": 126.978, "at": "2026-11-28T12:40:00.000+09:00"}
    assert (c["trigger_status"], c["trigger_id"]) == ("sent", "t_1")
    assert query("select trigger_status, trigger_id, stage_ms ? 'trigger' from aom.events where event_id = %s",
                 c["event_id"]) == [("sent", "t_1", True)]
    [(sid, device, reason, dur)] = query(
        "select session_id, device_id, end_reason, ended_at - started_at from aom.sessions where user_id = 'u_1'")
    assert (device, reason, dur.total_seconds()) == ("inject", "stop", 7)
    assert query("select text, stt from aom.transcripts where session_id = %s order by id", sid) == [
        ("다음 주 목요일은 휴강입니다", "inject"), ("네.", "inject"), ("그날 뭐 하지", "inject")]
    assert query("select event_id, models from aom.events where session_id = %s", sid) == [
        (c["event_id"], {"stt": "inject", "detect": detect.MODEL})]


def post(monkeypatch, reply):
    async def fake(user_input):
        return reply if "그날 뭐 하지" not in user_input else change()

    monkeypatch.setattr(detect, "ask", fake)
    r = TestClient(app).post(URL, json=body(), headers={"X-AOM-Token": "test-token"})
    assert r.status_code == 200
    return r.json()["changes"][0]


CALL = dict(call=True, kind="event", category="schedule", what="12월 3일(목) 휴강", evidence=[1])


def test_inject_not_called_no_trigger(monkeypatch, query, harness):
    c = post(monkeypatch, change(**CALL | {"call": False}))
    assert harness.requests == []
    assert query("select trigger_status, trigger_id, stage_ms ? 'save', stage_ms ? 'trigger' from aom.events"
                 " where event_id = %s", c["event_id"]) == [(None, None, True, False)]


def test_inject_save_fails_no_trigger(monkeypatch, db_url, harness):
    async def broken(*a):
        raise RuntimeError("DB 끊김")

    monkeypatch.setattr(routes.db, "insert_event", broken)
    c = post(monkeypatch, change(**CALL))
    assert c["called"] is True and c["event_id"] is None
    assert harness.requests == []  # 저장에 실패하면 보내지 않는다 (A-8 6.5)


def test_inject_trigger_failed(monkeypatch, query, harness):
    harness.replies = [(503, {"detail": "바쁨"})] * 4
    c = post(monkeypatch, change(**CALL))
    assert len(harness.requests) == 4 and harness.sleeps == [1, 2, 4]
    assert (c["trigger_status"], c["trigger_id"]) == ("failed", None)
    assert query("select trigger_status, trigger_id from aom.events where event_id = %s", c["event_id"]) == [
        ("failed", None)]


def test_inject_address_in_trigger(monkeypatch, query, harness):
    points = []

    async def address(lat, lng):
        points.append((lat, lng))
        return "서울특별시 중구 세종대로"

    monkeypatch.setattr(routes.geo, "address", address)
    post(monkeypatch, change(**CALL))
    [request] = harness.requests
    assert points == [(37.5665, 126.978)]
    assert json.loads(request.content)["location"]["address"] == "서울특별시 중구 세종대로"
