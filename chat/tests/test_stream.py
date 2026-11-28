import pytest
from conftest import send
from starlette.websockets import WebSocketDisconnect

STREAM = "/chat/v1/stream"


def open_stream(client, user_id):
    return client.websocket_connect(STREAM, headers={"X-User-Id": user_id})


def test_s1_user_header_required(client):
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(STREAM):
        pass


def current_idle(client):
    snapshot = client.get("/chat/v1/navi-state", headers={"X-User-Id": "u_1"}).json()
    assert snapshot["state"] == "idle" and snapshot["revision"] > 0
    return snapshot


def test_s2_ready_last_id(client):
    with open_stream(client, "u_9") as ws:
        assert ws.receive_json() == {"type": "ready", "last_id": 0, "navi_state": current_idle(client)}
    for n in range(3):
        send(client, "u_1", f"글 {n}", f"c{n}")
    with open_stream(client, "u_1") as ws:
        assert ws.receive_json() == {"type": "ready", "last_id": 3, "navi_state": current_idle(client)}


def test_s3_message_frame(client):
    with open_stream(client, "u_1") as ws:
        ws.receive_json()
        response = send(client, "u_1", "안녕", "c1")
        assert ws.receive_json() == {"type": "message", "message": response.json()["message"]}


def test_s4_every_connection(client):
    with open_stream(client, "u_1") as first, open_stream(client, "u_1") as second:
        first.receive_json()
        second.receive_json()
        message = send(client, "u_1", "안녕", "c1").json()["message"]
        assert first.receive_json()["message"] == message
        assert second.receive_json()["message"] == message


def test_s5_other_user_not_delivered(client):
    with open_stream(client, "u_3") as ws:
        ws.receive_json()
        send(client, "u_4", "남의 글", "b1")
        mine = send(client, "u_3", "내 글", "a1").json()["message"]
        assert ws.receive_json()["message"] == mine


def test_s6_resend_not_delivered(client):
    with open_stream(client, "u_1") as ws:
        ws.receive_json()
        first = send(client, "u_1", "안녕", "c1").json()["message"]
        assert send(client, "u_1", "안녕", "c1").status_code == 200
        second = send(client, "u_1", "또 안녕", "c2").json()["message"]
        assert ws.receive_json()["message"] == first
        assert ws.receive_json()["message"] == second
