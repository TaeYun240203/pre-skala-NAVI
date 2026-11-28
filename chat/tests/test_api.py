import dataclasses
import re

import pytest
from conftest import mcp_call, send
from starlette.websockets import WebSocketDisconnect

from app import state

AT_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}\+09:00$")
APP_KEYS = {"id", "role", "kind", "source", "reply_to", "text", "buttons", "notify", "at"}


def fill(client, user_id, count):
    for n in range(count):
        assert send(client, user_id, f"글 {n}", f"c{n}").status_code == 201


def read_ids(client, user_id, query=""):
    response = client.get(f"/chat/v1/messages{query}", headers={"X-User-Id": user_id})
    assert response.status_code == 200
    return [message["id"] for message in response.json()["messages"]]


def test_a1_user_header_required(client):
    for headers in ({}, {"X-User-Id": ""}, {"X-User-Id": "   "}):
        read = client.get("/chat/v1/messages", headers=headers)
        post = client.post(
            "/chat/v1/messages", headers=headers, json={"text": "안녕", "client_id": "c1"}
        )
        for response in (read, post):
            assert response.status_code == 400
            assert isinstance(response.json()["detail"], str)


def test_a2_send_message(client):
    response = send(client, "u_1", "안녕", "c1")
    assert response.status_code == 201
    message = response.json()["message"]
    assert set(message) == APP_KEYS
    assert message["role"] == "user"
    assert message["source"] == "typed"
    assert AT_PATTERN.match(message["at"])


def test_a3_same_client_id(client):
    first = send(client, "u_1", "안녕", "c1")
    second = send(client, "u_1", "안녕", "c1")
    assert second.status_code == 200
    assert second.json()["message"]["id"] == first.json()["message"]["id"]
    assert read_ids(client, "u_1") == [1]


def test_a4_same_client_id_other_text(client):
    send(client, "u_1", "안녕", "c1")
    assert send(client, "u_1", "잘 가", "c1").status_code == 409


def test_a5_invalid_body(client):
    responses = [
        send(client, "u_1", "", "c1"),
        send(client, "u_1", "안녕", None),
        client.post("/chat/v1/messages", headers={"X-User-Id": "u_1"}, json={"text": "안녕"}),
        send(client, "u_1", "안녕", ""),
        send(client, "u_1", "안녕", "c\x001"),
    ]
    for response in responses:
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)


def test_a6_latest_fifty(client):
    fill(client, "u_1", 120)
    assert read_ids(client, "u_1") == list(range(71, 121))


def test_a7_before_and_after(client):
    fill(client, "u_1", 120)
    assert read_ids(client, "u_1", "?before=71") == list(range(21, 71))
    assert read_ids(client, "u_1", "?after=100") == list(range(101, 121))


def test_a8_bad_query(client):
    for query in ("?before=1&after=2", "?limit=abc"):
        response = client.get(f"/chat/v1/messages{query}", headers={"X-User-Id": "u_1"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)


def test_a9_limit_clamped(client):
    fill(client, "u_1", 120)
    assert len(read_ids(client, "u_1", "?limit=0")) == 1
    assert len(read_ids(client, "u_1", "?limit=1000")) == 100


def test_a10_users_separated(client):
    send(client, "u_a", "안녕", "c1")
    assert read_ids(client, "u_b") == []


def test_a11_dead_button(client):
    asked = mcp_call(client, "u_1", "send_chat", {"text": "취소할까요?", "buttons": ["네"]})
    mcp_call(client, "u_1", "send_chat", {"text": "하나 더 알려 드려요"})
    response = send(client, "u_1", "네", "c1", reply_to=asked["structuredContent"]["id"])
    assert response.status_code == 409
    assert isinstance(response.json()["detail"], str)
    assert read_ids(client, "u_1") == [1, 2]


def test_a12_health(client):
    assert client.get("/chat/health").status_code == 200


def test_a13_app_token(client, monkeypatch):
    monkeypatch.setattr(state, "settings", dataclasses.replace(state.settings, app_token="secret"))
    url = "/chat/v1/messages"
    assert client.get(url, headers={"X-User-Id": "u_1"}).status_code == 401
    wrong = {"X-User-Id": "u_1", "X-App-Token": "nope"}
    assert client.get(url, headers=wrong).status_code == 401
    right = {"X-User-Id": "u_1", "X-App-Token": "secret"}
    assert client.get(url, headers=right).status_code == 200
    assert client.get("/chat/health").status_code == 200
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/chat/v1/stream", headers=wrong):
        pass
