import pytest
from fastapi.testclient import TestClient

from aom import detect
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


def test_inject_returns_changes(monkeypatch, query):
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
    assert set(c["stage_ms"]) == {"stt", "detect", "gate", "save"}
    [(sid, device, reason, dur)] = query(
        "select session_id, device_id, end_reason, ended_at - started_at from aom.sessions where user_id = 'u_1'")
    assert (device, reason, dur.total_seconds()) == ("inject", "stop", 7)
    assert query("select text, stt from aom.transcripts where session_id = %s order by id", sid) == [
        ("다음 주 목요일은 휴강입니다", "inject"), ("네.", "inject"), ("그날 뭐 하지", "inject")]
    assert query("select event_id, models from aom.events where session_id = %s", sid) == [
        (c["event_id"], {"stt": "inject", "detect": detect.MODEL})]
