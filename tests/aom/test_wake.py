import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from aom import detect, trigger, wake
from main import app

KST = timezone(timedelta(hours=9))
T0 = datetime(2026, 11, 28, 12, 40, tzinfo=KST)


@pytest.mark.parametrize("text,command", [
    ("NAVI야 내일 일정 알려줘", "내일 일정 알려줘"),
    ("navi, 메일 확인해 줘", "메일 확인해 줘"),
    ("나비야 지금 몇 시야?", "지금 몇 시야"),
    ("아 내비야 그거 메모해 줘", "그거 메모해 줘"),
    ("네비아, 알람 맞춰 줘.", "알람 맞춰 줘"),
    ("NAVI야", ""),
    ("나비야!", ""),
])
def test_split_finds_the_wake_word(text, command):
    assert wake.split(text) == command


@pytest.mark.parametrize("text", ["내비게이션 켜 줘", "나비가 날아간다", "네비 업데이트 했어?", "나비야자 나무", "내일 일정 알려줘"])
def test_split_ignores_other_words(text):
    assert wake.split(text) is None


def test_listener_waits_for_the_next_sentence():
    listener = wake.Listener()
    assert listener.hear(T0, T0 + timedelta(seconds=1), "NAVI야") == (True, None)
    assert listener.hear(T0 + timedelta(seconds=3), T0 + timedelta(seconds=5), "내일 일정 알려줘.") == (True, "내일 일정 알려줘")
    assert listener.hear(T0 + timedelta(seconds=6), T0 + timedelta(seconds=7), "고마워") == (False, None)


def test_listener_gives_up_after_follow_window():
    listener = wake.Listener()
    listener.hear(T0, T0 + timedelta(seconds=1), "나비야")
    late = T0 + timedelta(seconds=1 + wake.FOLLOW_S + 1)
    assert listener.hear(late, late + timedelta(seconds=1), "내일 일정 알려줘") == (False, None)


def test_voice_body():
    assert trigger.voice_body("s1-x", "내일 일정 알려줘", T0, "1") == {
        "type": "voice", "utterance_id": "s1-x", "text": "내일 일정 알려줘",
        "at": "2026-11-28T12:40:00.000+09:00", "speaker": "1",
    }


def test_send_voice(harness):
    assert asyncio.run(trigger.send_voice("u_1", "s1-x", "알람 맞춰 줘", T0, None)) == ("sent", "t_1")
    [r] = harness.requests
    assert r.headers["X-User-Id"] == "u_1" and json.loads(r.content)["type"] == "voice"


def test_inject_sends_command_and_skips_gate(monkeypatch, query, harness):
    """호출어 문장은 LLM 판단을 거치지 않고 voice 트리거로 바로 간다."""
    monkeypatch.setenv("AOM_WS_TOKEN", "test-token")
    asked = []

    async def fake(user_input):
        asked.append(user_input)
        return {k: "" for k in detect.SCHEMA["properties"]} | {"call": False, "question": False, "kind": "none",
                                                                "category": "other", "evidence": []}

    monkeypatch.setattr(detect, "ask", fake)
    body = {"user_id": "u_1", "sentences": [
        {"speaker": "1", "text": "NAVI야", "start": "2026-11-28T12:40:00+09:00", "end": "2026-11-28T12:40:01+09:00"},
        {"speaker": "1", "text": "내일 일정 알려줘", "start": "2026-11-28T12:40:02+09:00", "end": "2026-11-28T12:40:04+09:00"},
        {"speaker": "2", "text": "오늘 날씨 좋다", "start": "2026-11-28T12:40:05+09:00", "end": "2026-11-28T12:40:06+09:00"},
    ]}
    r = TestClient(app).post("/aom/v1/inject", json=body, headers={"X-AOM-Token": "test-token"})
    assert r.status_code == 200
    assert r.json()["commands"] == [{"after": 2, "text": "내일 일정 알려줘", "trigger_status": "sent"}]
    [req] = harness.requests
    sent = json.loads(req.content)
    assert (sent["type"], sent["text"], sent["speaker"]) == ("voice", "내일 일정 알려줘", "1")
    assert len(asked) == 1 and "NAVI" not in asked[0] and "내일 일정 알려줘" not in asked[0]
