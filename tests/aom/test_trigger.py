import asyncio
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from aom import trigger

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "aom"))
import fake_harness  # noqa: E402

KST = timezone(timedelta(hours=9))
T0 = datetime(2026, 11, 28, 12, 41, 3, tzinfo=KST)
BUSY = (503, {"detail": "바쁨"})


def change(**over):
    out = {"event_id": "e_5521", "kind": "event", "category": "schedule",
           "when_start": T0, "when_end": T0 + timedelta(seconds=17),
           "who": "유저의 지인", "where": "식당", "what": "내일 일정을 물었다", "how": "대화로", "why": "미상",
           "detail": "합석", "current_state": "식사 중", "called": True, "reason": "일정 발화", "prompt": "메모",
           "location": (T0 + timedelta(milliseconds=120), 37.4021, 127.1086),
           "call": True, "evidence": [1], "stage_ms": {"detect": 1}}
    out.update(over)
    return out


def send(**over):
    return asyncio.run(trigger.send("u_1", change(**over)))


def test_body():
    assert trigger.body(change()) == {
        "type": "aom", "event_id": "e_5521", "kind": "event", "category": "schedule",
        "when": {"start": "2026-11-28T12:41:03.000+09:00", "end": "2026-11-28T12:41:20.000+09:00"},
        "context": {"who": "유저의 지인", "where": "식당", "what": "내일 일정을 물었다", "how": "대화로",
                    "why": "미상", "detail": "합석"},
        "current_state": "식사 중", "reason": "일정 발화", "prompt": "메모",
        "location": {"lat": 37.4021, "lng": 127.1086, "at": "2026-11-28T12:41:03.120+09:00"},
    }
    assert "location" not in trigger.body(change(location=None))


def test_send_sent(harness, monkeypatch):
    monkeypatch.delenv("HARNESS_TRIGGER_URL", raising=False)
    assert send() == ("sent", "t_1")
    [r] = harness.requests
    assert (r.method, str(r.url)) == ("POST", "http://localhost:8080/harness/v1/triggers")
    assert r.headers["X-User-Id"] == "u_1"
    assert json.loads(r.content) == trigger.body(change())


def test_send_url_env(harness, monkeypatch):
    monkeypatch.setenv("HARNESS_TRIGGER_URL", "http://harness:8000/harness/v1/triggers")
    send()
    assert str(harness.requests[0].url) == "http://harness:8000/harness/v1/triggers"


def test_send_internal_token(harness, monkeypatch):
    monkeypatch.setenv("INTERNAL_TOKEN", "it_1")
    send()
    assert harness.requests[0].headers["X-Internal-Token"] == "it_1"


def test_send_no_internal_token(harness, monkeypatch):
    monkeypatch.setenv("INTERNAL_TOKEN", "")
    send()
    monkeypatch.delenv("INTERNAL_TOKEN")
    send()
    assert ["X-Internal-Token" in r.headers for r in harness.requests] == [False, False]


def test_send_duplicate(harness):
    harness.replies = [(200, {"trigger_id": "t_7", "duplicate": True})]
    assert send() == ("duplicate", "t_7")


def test_send_503_then_ok(harness):
    harness.replies = [BUSY, BUSY]
    assert send() == ("sent", "t_3")
    assert harness.sleeps == [1, 2]


def test_send_no_response(harness):
    harness.replies = [httpx.ConnectError("거절"), httpx.ReadTimeout("5초"), BUSY, httpx.ConnectTimeout("5초")]
    assert send() == ("failed", None)
    assert len(harness.requests) == 4 and harness.sleeps == [1, 2, 4]


def test_send_422_no_retry(harness, caplog):
    harness.replies = [(422, {"detail": "type을 모른다"})]
    with caplog.at_level(logging.WARNING, logger="aom"):
        assert send() == ("failed", None)
    assert len(harness.requests) == 1 and harness.sleeps == []
    assert "type을 모른다" in caplog.text


def test_timeout_5s(monkeypatch):
    monkeypatch.undo()  # 가짜 하네스 fixture를 걷고 진짜 client를 본다
    assert trigger.client().timeout == httpx.Timeout(5)
    assert trigger.RETRY_S == (1, 2, 4)


def test_fake_harness():
    fake_harness.reset("503", times=1)
    c, body = TestClient(fake_harness.app), trigger.body(change())
    post = lambda **kw: c.post("/harness/v1/triggers", **({"json": body, "headers": {"X-User-Id": "u_1"}} | kw))  # noqa: E731
    assert post().status_code == 503
    first = post()
    assert first.status_code == 202 and first.json()["duplicate"] is False
    again = post()
    assert again.status_code == 200 and again.json() == {"trigger_id": first.json()["trigger_id"], "duplicate": True}
    assert post(headers={}).status_code == 400
    assert post(json={"type": "aom"}).status_code == 422


def test_body_address():
    assert trigger.body(change(address="서울특별시 강남구"))["location"]["address"] == "서울특별시 강남구"
    assert "address" not in trigger.body(change(address=None))["location"]
    assert "location" not in trigger.body(change(location=None, address="서울특별시 강남구"))


def test_body_moment():
    assert trigger.body(change(kind="state", moment="leave"))["moment"] == "leave"
    assert "moment" not in trigger.body(change(moment="none"))
