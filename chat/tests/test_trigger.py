import asyncio
import dataclasses
import json

import httpx
import pytest
from conftest import INTERNAL_TOKEN, send

from app import state, trigger
from app.timeutil import format_at, now

URL = "http://harness.test/harness/v1/triggers"


@pytest.fixture
def slept(monkeypatch):
    seconds = []

    async def fake_sleep(delay):
        seconds.append(delay)

    monkeypatch.setattr(trigger.asyncio, "sleep", fake_sleep)
    return seconds


def run(handler, row, internal_token=None):
    requests = []

    def record(request):
        requests.append(request)
        return handler(len(requests))

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(record)) as client:
            return await trigger.send_chat_trigger(URL, "u_1", row, client, internal_token)

    return asyncio.run(go()), requests


def row(message_id=128, source="typed", reply_to=None, text="알람 어떻게 돼 있어?"):
    return {"id": message_id, "text": text, "at": now(), "source": source, "reply_to": reply_to}


def test_tr1_bodies_and_headers(slept):
    typed = row()
    pressed = row(130, "button", 129, "취소해줘")
    for message, expected_extra in ((typed, {}), (pressed, {"reply_to": 129})):
        ok, requests = run(lambda n: httpx.Response(202), message)
        assert ok is True
        assert len(requests) == 1
        request = requests[0]
        assert request.headers["x-user-id"] == "u_1"
        assert request.headers["content-type"] == "application/json"
        assert json.loads(request.content) == {
            "type": "chat",
            "message_id": message["id"],
            "text": message["text"],
            "at": format_at(message["at"]),
            "source": message["source"],
            **expected_extra,
        }
    assert slept == []


def test_tr_internal_token_header(slept):
    ok, requests = run(lambda n: httpx.Response(202), row(), "secret-for-test")
    assert ok is True
    assert requests[0].headers.get_list("x-internal-token") == ["secret-for-test"]
    _, without = run(lambda n: httpx.Response(202), row())
    assert "x-internal-token" not in without[0].headers


def test_tr2_retry_then_success(slept):
    ok, requests = run(lambda n: httpx.Response(503 if n < 3 else 202), row())
    assert ok is True
    assert len(requests) == 3
    assert slept == [1, 2]


def test_tr3_gives_up_after_four(slept):
    ok, requests = run(lambda n: httpx.Response(503), row())
    assert ok is False
    assert len(requests) == 4
    assert slept == [1, 2, 4]


def test_tr4_connection_failure_retried(slept):
    def refuse(n):
        raise httpx.ConnectError("연결 거부")

    ok, requests = run(refuse, row())
    assert ok is False
    assert len(requests) == 4
    assert slept == [1, 2, 4]


def test_tr5_other_status_not_retried(slept):
    ok, requests = run(lambda n: httpx.Response(422), row())
    assert ok is False
    assert len(requests) == 1


@pytest.fixture
def calls(monkeypatch):
    received = []

    async def fake_send(url, user_id, message, internal_token=None):
        received.append((url, user_id, message["id"], internal_token))
        return True

    monkeypatch.setattr(trigger, "send_chat_trigger", fake_send)
    return received


def test_tr6_no_url_no_trigger(client, calls):
    assert send(client, "u_1", "안녕", "c1").status_code == 201
    client.get("/chat/health")
    assert calls == []


def test_tr7_trigger_once(client, calls, monkeypatch):
    monkeypatch.setattr(
        state, "settings", dataclasses.replace(state.settings, harness_trigger_url=URL)
    )
    first = send(client, "u_1", "안녕", "c1")
    assert first.status_code == 201
    assert send(client, "u_1", "안녕", "c1").status_code == 200
    client.get("/chat/health")
    assert calls == [(URL, "u_1", first.json()["message"]["id"], INTERNAL_TOKEN)]
