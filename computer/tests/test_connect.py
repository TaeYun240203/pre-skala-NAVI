from contextlib import ExitStack

from conftest import assert_rejected, connect

from app import connect as entrance
from app import state


def hello(target="local", width=1232, height=800):
    return {"type": "hello", "target": target, "screen": {"width": width, "height": height}}


def test_k1_missing_authorization(client):
    with connect(client, None, None) as socket:
        assert_rejected(socket, "unauthorized", 1008)


def test_k2_malformed_authorization(client, fake_backend_calls):
    for token in ("Bearer ", "Bearer    ", "Basic sample"):
        with connect(client, token, None) as socket:
            assert_rejected(socket, "unauthorized", 1008)
    assert not fake_backend_calls


def test_k3_backend_unauthorized(client):
    with connect(client, "Bearer wrong", None) as socket:
        assert_rejected(socket, "unauthorized", 1008)


def test_k4_backend_unavailable(client):
    with connect(client, "Bearer down", None) as socket:
        assert_rejected(socket, "auth_unavailable", 1011)


def test_k5_ready_and_status(client, fake_backend_calls):
    with connect(client, "Bearer good", hello()) as socket:
        assert socket.receive_json() == {"type": "ready", "user_id": "u_1"}
        assert state.hub.status("u_1")["local"] == {
            "connected": True, "width": 1232, "height": 800
        }
    assert fake_backend_calls == ["Bearer good"]


def test_k6_bad_hello(client):
    for message in (
        hello("phone"), hello(width="1232"), hello(height=0), hello(width=True),
        {**hello(), "type": "ready"},
    ):
        with connect(client, "Bearer good", message) as socket:
            assert_rejected(socket, "bad_hello", 1008)
    with connect(client, "Bearer good", None) as socket:
        socket.send_text("{")
        assert_rejected(socket, "bad_hello", 1008)
    with connect(client, "Bearer good", None) as socket:
        socket.send_bytes(b'{"type":"hello"}')
        assert_rejected(socket, "bad_hello", 1008)


def test_k7_hello_deadline(client, monkeypatch):
    monkeypatch.setattr(entrance, "HELLO_TIMEOUT_S", 0.2)
    with connect(client, "Bearer good", None) as socket:
        assert_rejected(socket, "bad_hello", 1008)


def test_k8_only_matching_user_and_target_conflict(client):
    with ExitStack() as stack:
        first = stack.enter_context(connect(client, "Bearer good", hello()))
        assert first.receive_json()["type"] == "ready"
        initial_conn = state.hub.get("u_1", "local")
        with connect(client, "Bearer good", hello()) as duplicate:
            assert_rejected(duplicate, "already_connected", 1008)
        assert state.hub.get("u_1", "local") is initial_conn
        workspace = stack.enter_context(connect(client, "Bearer good", hello("workspace")))
        other_user = stack.enter_context(connect(client, "Bearer good2", hello()))
        assert workspace.receive_json() == {"type": "ready", "user_id": "u_1"}
        assert other_user.receive_json() == {"type": "ready", "user_id": "u_2"}


def test_k9_ignore_bad_frames_and_reconnect(client):
    with connect(client, "Bearer good", hello()) as socket:
        assert socket.receive_json()["type"] == "ready"
        conn = state.hub.get("u_1", "local")
        socket.send_text("not json")
        socket.send_json({"type": "unknown"})
        socket.send_json({"type": "result"})
        assert conn is not None and state.hub.get("u_1", "local") is conn
    assert not state.hub.status("u_1")["local"]["connected"]
    with connect(client, "Bearer good", hello()) as socket:
        assert socket.receive_json()["type"] == "ready"
