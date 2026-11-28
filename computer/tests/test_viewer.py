import re
from datetime import datetime, timedelta

import pytest
from conftest import FakeConn, assert_rejected, mcp_call, ticket, wait_sent
from fastapi import WebSocketDisconnect

from app import state, viewer

HEADERS = {"X-User-Id": "u_1", "X-App-Token": "viewer-test", "Authorization": "Bearer good"}
SCREEN_PATH = "/workspace/v1/screen"
TERMINAL_PATH = "/workspace/v1/terminal"


@pytest.fixture
def workspace(client):
    conn = FakeConn(state.hub, target="workspace")
    assert state.hub.add(conn)
    return conn


def issued(client, purpose):
    response = ticket(client, purpose)
    assert response.status_code == 200
    return response.json()["ticket"]


def assert_handshake_rejected(client, path, value=None):
    params = {} if value is None else {"ticket": value}
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(path, params=params):
        pass


def assert_closed(socket, code):
    with pytest.raises(WebSocketDisconnect) as exc:
        socket.receive_bytes()
    assert exc.value.code == code


def test_v1_ticket_shape_and_expiry(client, workspace):
    response = ticket(client, "screen")
    assert response.status_code == 200
    body = response.json()
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,128}", body["ticket"])
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+09:00", body["expires_at"])
    expiry = datetime.fromisoformat(body["expires_at"])
    assert abs(expiry - datetime.now(expiry.tzinfo) - timedelta(seconds=30)) < timedelta(seconds=1)


def test_v2_ticket_authentication_order(client, workspace):
    for headers, status in (
        ({"Authorization": "Bearer wrong"}, 400),
        ({**HEADERS, "X-App-Token": "wrong", "Authorization": "Bearer down"}, 401),
        ({**HEADERS, "Authorization": "Bearer wrong"}, 401),
        ({**HEADERS, "Authorization": "Bearer good2"}, 401),
        ({**HEADERS, "Authorization": "Bearer down"}, 503),
    ):
        response = ticket(client, "screen", headers)
        assert response.status_code == status
        assert set(response.json()) == {"detail"}


def test_v3_invalid_ticket_purpose(client, workspace):
    for kwargs in ({"json": {}}, {"json": {"for": "audio"}}, {"content": "{"}):
        response = client.post("/workspace/v1/tickets", headers=HEADERS, **kwargs)
        assert response.status_code == 422


def test_v4_workspace_required(client):
    assert ticket(client, "screen").status_code == 404
    assert state.hub.add(FakeConn(state.hub, target="local"))
    assert ticket(client, "screen").status_code == 404


def test_v5_screen_rejects_invalid_tickets(client, workspace, monkeypatch):
    assert_handshake_rejected(client, SCREEN_PATH)
    assert_handshake_rejected(client, SCREEN_PATH, "unknown")
    terminal_ticket = issued(client, "terminal")
    assert_handshake_rejected(client, SCREEN_PATH, terminal_ticket)
    assert_handshake_rejected(client, TERMINAL_PATH, terminal_ticket)
    monkeypatch.setattr(viewer, "TICKET_SECONDS", 0)
    expired = issued(client, "screen")
    assert_handshake_rejected(client, SCREEN_PATH, expired)
    assert not workspace.sent


def test_v6_bidirectional_binary_and_close(client, workspace):
    params = {"ticket": issued(client, "screen")}
    with client.websocket_connect(SCREEN_PATH, params=params) as panel:
        ask = wait_sent(workspace, "stream")
        assert ask["kind"] == "screen"
        remote = "/computer/v1/stream"
        remote_params = {"id": ask["id"]}
        headers = {"Authorization": "Bearer good"}
        with client.websocket_connect(remote, params=remote_params, headers=headers) as executor:
            executor.send_text("무시할 텍스트")
            executor.send_bytes(b"RFB 003.008\n")
            assert panel.receive_bytes() == b"RFB 003.008\n"
            panel.send_text("무시할 텍스트")
            panel.send_bytes(b"\x00\xff")
            assert executor.receive_bytes() == b"\x00\xff"
            with client.websocket_connect(remote, params=remote_params, headers=headers) as duplicate:
                assert_rejected(duplicate, "bad_stream", 1008)
        assert_closed(panel, 1000)
    assert not state.viewer.streams


def test_v7_binary_subprotocol(client, workspace):
    params = {"ticket": issued(client, "screen")}
    with client.websocket_connect(SCREEN_PATH, params=params, subprotocols=["binary"]) as panel:
        assert panel.accepted_subprotocol == "binary"


def test_v8_stream_requires_matching_user(client, workspace, monkeypatch):
    monkeypatch.setattr(viewer, "STREAM_WAIT_S", 0.2)
    params = {"ticket": issued(client, "screen")}
    with client.websocket_connect(SCREEN_PATH, params=params) as panel:
        ask = wait_sent(workspace, "stream")
        with client.websocket_connect(
            "/computer/v1/stream", params={"id": ask["id"]}, headers={"Authorization": "Bearer good2"}
        ) as other:
            assert_rejected(other, "bad_stream", 1008)
        assert_closed(panel, 1011)


def receive_output(socket):
    payload = socket.receive_json()
    assert payload["type"] == "output"
    return payload["data"]


def mock_shell(conn, exit_code=0, stdout=""):
    conn.answers["shell"] = {"ok": True, "data": {
        "exit_code": exit_code, "stdout": stdout, "stderr": "", "timed_out": False,
        "truncated": False, "duration_ms": 20,
    }}


def test_v9_workspace_shell_updates_terminal(client, workspace):
    mock_shell(workspace, 3, "a\nb")
    command = "printf a"
    params = {"ticket": issued(client, "terminal")}
    with client.websocket_connect(TERMINAL_PATH, params=params) as panel:
        result = mcp_call(client, "u_1", "computer_shell", {"target": "workspace", "command": command})
        assert not result.get("isError")
        expected = f"$ {command}\r\na\r\nb\r\n[exit 3]\r\n"
        text = ""
        while len(text) < len(expected):
            text += receive_output(panel)
        assert text == expected


def test_v10_terminal_replays_last_64000_characters(client, workspace):
    feed = state.viewer.feed("u_1")
    source = "이전" * 18_000 + "가" * 64_000
    client.portal.call(feed.write, source)
    params = {"ticket": issued(client, "terminal")}
    with client.websocket_connect(TERMINAL_PATH, params=params) as panel:
        replay = [receive_output(panel)]
        client.portal.call(feed.write, "새 출력")
        while (part := receive_output(panel)) != "새 출력":
            replay.append(part)
        assert all(len(part) <= 16_000 for part in replay)
        assert "".join(replay) == source[-64_000:]


def test_v11_terminal_ignores_app_frames(client, workspace):
    feed = state.viewer.feed("u_1")
    client.portal.call(feed.write, "a\r\nb\n")
    params = {"ticket": issued(client, "terminal")}
    with client.websocket_connect(TERMINAL_PATH, params=params) as panel:
        assert receive_output(panel) == "a\r\nb\r\n"
        panel.send_text("무시할 텍스트")
        panel.send_bytes(b"\xff")
        assert client.portal.call(feed.replay) == ["a\r\nb\r\n"]
        client.portal.call(feed.write, "새 출력")
        assert receive_output(panel) == "새 출력"
        assert client.portal.call(feed.replay) == ["a\r\nb\r\n새 출력"]


def test_v12_terminal_ticket_cannot_be_reused_and_local_is_private(client, workspace):
    token = issued(client, "terminal")
    with client.websocket_connect(TERMINAL_PATH, params={"ticket": token}):
        pass
    assert_handshake_rejected(client, TERMINAL_PATH, token)
    local = FakeConn(state.hub, target="local")
    mock_shell(local, stdout="로컬 출력")
    assert state.hub.add(local)
    result = mcp_call(client, "u_1", "computer_shell", {"target": "local", "command": "ls"})
    assert not result.get("isError")
    assert not state.viewer.feed("u_1").replay()


def test_v13_screen_workspace_disconnected_after_ticket(client, workspace):
    params = {"ticket": issued(client, "screen")}
    state.hub.remove(workspace)
    with client.websocket_connect(SCREEN_PATH, params=params) as panel:
        assert_closed(panel, 1011)


def test_interactive_ticket_needs_capable_workspace_and_separate_purpose(client, workspace):
    assert ticket(client, "terminal_input").status_code == 422
    workspace.terminal_input = True
    readonly = issued(client, "terminal")
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(
        TERMINAL_PATH, params={"ticket": readonly, "interactive": "1"}
    ):
        pass
    interactive = issued(client, "terminal_input")
    assert_handshake_rejected(client, TERMINAL_PATH, interactive)
    assert not workspace.sent


def test_interactive_terminal_input_resize_feed_and_limits(client, workspace):
    workspace.terminal_input = True
    params = {"ticket": issued(client, "terminal_input"), "interactive": "1"}
    feed = state.viewer.feed("u_1")
    with client.websocket_connect(TERMINAL_PATH, params=params) as panel:
        ask = wait_sent(workspace, "stream")
        assert ask["kind"] == "terminal"
        path = "/computer/v1/stream"
        remote = {"id": ask["id"]}
        with client.websocket_connect(path, params=remote, headers={"Authorization": "Bearer good2"}) as other:
            assert_rejected(other, "bad_stream", 1008)
        with client.websocket_connect(path, params=remote, headers={"Authorization": "Bearer good"}) as executor:
            executor.send_text("ready")
            assert panel.receive_json() == {"type": "ready", "input": True}
            panel.send_json({"type": "input", "data": "한글\r"})
            assert executor.receive_bytes() == "한글\r".encode()
            panel.send_json({"type": "resize", "cols": 101, "rows": 32})
            assert executor.receive_text() == "101 32"
            word = "출력".encode()
            executor.send_bytes(word[:1])
            executor.send_bytes(word[1:])
            assert receive_output(panel) == "출력"
            client.portal.call(feed.write, "에이전트\n")
            assert receive_output(panel) == "에이전트\r\n"
            assert client.portal.call(feed.replay) == ["에이전트\r\n"]
            panel.send_json({"type": "input", "data": "가" * 6000})
            assert_closed(panel, 1009)
    assert not state.viewer.streams
