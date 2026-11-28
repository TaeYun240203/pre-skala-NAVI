import asyncio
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
    call = over.pop("call", False)  # 부를지는 verdict에서 나온다
    out = {k: "" for k in detect.SCHEMA["properties"]}
    out.update(verdict="user_schedule" if call else "nothing_new", kind="none", category="other", evidence=[])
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
    assert set(c["stage_ms"]) == {"stt", "detect", "gate", "save", "trigger", "fill"}
    assert (c["who"], c["reason"], c["prompt"]) == ("채운 사람", detect.VERDICTS["user_schedule"], "") and "input" not in c
    [req] = harness.requests  # 저장 뒤 한 번 보낸다 (A-2 3.1)
    sent = json.loads(req.content)
    assert req.headers["X-User-Id"] == "u_1" and sent["event_id"] == c["event_id"]
    assert sent["location"] == {"lat": 37.5665, "lng": 126.978, "at": "2026-11-28T12:40:00.000+09:00"}
    assert sent["context"]["what"] == "12월 3일(목) 휴강" and sent["context"]["who"] == ""  # 채우기를 기다리지 않는다
    assert (c["trigger_status"], c["trigger_id"]) == ("sent", "t_1")
    assert query("select trigger_status, trigger_id, stage_ms ? 'trigger', context->>'who', current_state, reason"
                 " from aom.events where event_id = %s",
                 c["event_id"]) == [("sent", "t_1", True, "채운 사람", "채운 상태", detect.VERDICTS["user_schedule"])]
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


def test_inject_not_called_no_trigger(monkeypatch, query, harness, filled):
    c = post(monkeypatch, change(**CALL | {"call": False}))
    assert harness.requests == [] and len(filled) == 1  # 보내지는 않지만 참은 까닭과 나머지 칸은 채운다
    assert query("select trigger_status, trigger_id, stage_ms ? 'save', stage_ms ? 'trigger', reason from aom.events"
                 " where event_id = %s", c["event_id"]) == [(None, None, True, False, detect.VERDICTS["nothing_new"])]


def test_inject_save_fails_no_trigger(monkeypatch, db_url, harness):
    async def broken(*a):
        raise RuntimeError("DB 끊김")

    monkeypatch.setattr(routes.db, "insert_event", broken)
    c = post(monkeypatch, change(**CALL))
    assert c["called"] is True and c["event_id"] is None
    assert harness.requests == []  # 저장에 실패하면 보내지 않는다 (A-8 6.5)
    assert "input" not in c  # LLM 입력(직전 상태·최근 사건 포함)은 응답에 싣지 않는다


def test_inject_retry_sends_same_body(monkeypatch, harness):
    """503 뒤 재시도 사이에 채우기가 끝나도 같은 event_id로 같은 본문(채우기 전 칸)을 보낸다."""
    harness.replies = [(503, {"detail": "바쁨"})]
    c = post(monkeypatch, change(**CALL))
    first, retry = harness.requests
    assert c["who"] == "채운 사람" and json.loads(first.content)["context"]["who"] == ""
    assert first.content == retry.content


def test_inject_trigger_result_saved_before_fill(monkeypatch, query, harness):
    """트리거 결과는 채우기를 기다리지 않고 적는다. 채우는 사이에 프로세스가 죽어도 남는다."""
    seen = []

    async def slow_fill(change, user_input):
        await asyncio.sleep(0.3)
        seen.append(query("select trigger_status, trigger_id from aom.events where event_id = %s", change["event_id"]))

    monkeypatch.setattr(detect, "fill", slow_fill)
    c = post(monkeypatch, change(**CALL))
    assert seen == [[("sent", "t_1")]]
    assert query("select trigger_status from aom.events where event_id = %s", c["event_id"]) == [("sent",)]


def test_inject_trigger_failed(monkeypatch, query, harness):
    harness.replies = [(503, {"detail": "바쁨"})] * 4
    c = post(monkeypatch, change(**CALL))
    assert len(harness.requests) == 4 and harness.sleeps == [1, 2, 4]
    assert (c["trigger_status"], c["trigger_id"]) == ("failed", None)
    assert query("select trigger_status, trigger_id from aom.events where event_id = %s", c["event_id"]) == [
        ("failed", None)]


def test_inject_wake_triggers_without_llm(monkeypatch, query, harness, filled):
    async def never(user_input):
        raise AssertionError("호명은 LLM을 부르지 않는다")

    monkeypatch.setattr(detect, "ask", never)
    b = body() | {"sentences": [{"speaker": "1", "text": "나비야, 내일 알람 뭐 있어?",
                                 "start": "2026-11-28T12:40:01+09:00", "end": "2026-11-28T12:40:03+09:00"}]}
    r = TestClient(app).post(URL, json=b, headers={"X-AOM-Token": "test-token"})
    (c,) = r.json()["changes"]
    sent = json.loads(harness.requests[0].content)
    assert c["trigger_status"] == "sent" and filled == []
    assert sent["context"]["what"] == "호명: 내일 알람 뭐 있어?" and sent["prompt"] == detect.WAKE_MEMO
    assert query("SELECT called, reason FROM aom.events WHERE event_id = %s", c["event_id"]) == [(True, "호명")]


def test_inject_track_only(monkeypatch, query):
    """문장 없이 이동 경로만 넣어도 이동 분류가 바뀔 때 한 회차 돈다."""
    inputs = []

    async def fake(user_input):
        inputs.append(user_input)
        return change(verdict="state_only" if "state_only" in detect.VERDICTS else "user_state", kind="state", what="탈것으로 이동 중")

    monkeypatch.setattr(detect, "ask", fake)
    track = [{"at": f"2026-11-28T12:40:{i * 5:02}+09:00", "lat": 37.5 + i * 46 / 111195, "lng": 127.0} for i in range(12)]
    r = TestClient(app).post(URL, json={"user_id": "u_1", "track": track}, headers={"X-AOM-Token": "test-token"})
    assert r.status_code == 200
    [c] = r.json()["changes"]
    assert (c["kind"], c["after"], c["what"], c["when_end"]) == ("state", 0, "탈것으로 이동 중", "2026-11-28T12:40:25+09:00")
    assert len(inputs) == 1 and "이동: [방금 바뀜] 탈것 속도로 이동 중" in inputs[0]
    assert query("select count(*) from aom.locations") == [(12,)]
