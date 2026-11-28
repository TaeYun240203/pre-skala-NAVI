import json

import pytest
import wire


def test_w1_parse_server():
    messages = [
        {"type": "ready", "user_id": "u_1"},
        {"type": "run", "id": "c_1", "tool": "shell", "args": {"command": "ls", "timeout_s": 60}},
        {"type": "run", "id": "c_2", "tool": "screenshot", "args": {}},
        {"type": "run", "id": "c_3", "tool": "input", "args": {"action": "type", "text": "가"}},
        {"type": "cancel", "id": "c_1"},
        {"type": "error", "code": "already_connected", "message": "연결 중"},
    ]
    for message in messages:
        assert wire.parse_server(json.dumps(message)) == message


def test_w2_reject_invalid_frames():
    for frame in (
        "글", "[]", "{}", '{"type":"unknown"}', '{"type":[]}',
        '{"type":"run","id":"","tool":"shell","args":{}}',
        '{"type":"run","id":"x","tool":"shell","args":"ls"}',
        '{"type":"cancel","id":"x","extra":NaN}',
        '{"type":"cancel","id":"x","extra":' + "[" * 2_000 + "]" * 2_000 + "}",
        b'{"type":"cancel","id":"x"}',
    ):
        assert wire.parse_server(frame) is None


def test_w3_unsupported():
    for tool in ("unknown", "browse"):
        with pytest.raises(wire.ArgProblem) as error:
            wire.check_args(tool, {})
        assert error.value.code == "unsupported"


def test_w4_split_lines():
    dropped = []
    reader = wire.LineReader(dropped.append)
    assert reader.feed(b"he") == []
    assert reader.feed(b"llo\r\n\n\r\n" + b"x" * 65_535) == [b"hello"]
    assert reader.feed(b"x" + b"\r\nnext\n") == [b"next"]
    assert dropped == [65_537]
    assert reader.feed(b"y" * 65_536 + b"\n") == [b"y" * 65_536]


def test_w5_parse_desktop():
    valid = b'{"type":"approve_reply","id":"a1","allow":true}'
    assert wire.parse_desktop(valid) == {"type": "approve_reply", "id": "a1", "allow": True}
    for line in (
        valid.replace(b"true", b"1"), valid.replace(b"a1", b""),
        valid.replace(b"approve_reply", b"state"), valid.replace(b"a1", b"\xff"),
        valid.replace(b"true", b"Infinity"),
    ):
        assert wire.parse_desktop(line) is None


def test_w6_encode():
    assert wire.hello("local", 1232, 800) == {
        "type": "hello", "target": "local", "screen": {"width": 1232, "height": 800},
    }
    assert wire.result_ok("c_1", {"width": 1232}, "abc") == {
        "type": "result", "id": "c_1", "ok": True, "data": {"width": 1232}, "image": "abc",
    }
    assert wire.result_ok("c_1", {}) == {"type": "result", "id": "c_1", "ok": True, "data": {}}
    assert wire.result_error("c_1", "denied", "거절") == {
        "type": "result", "id": "c_1", "ok": False, "error": "denied", "message": "거절",
    }
    assert wire.state(True) == {"type": "state", "connected": True}
    request = wire.approve_request("a1", "computer", "한글")
    assert request == {"type": "approve_request", "id": "a1", "kind": "computer", "summary": "한글"}
    assert wire.approve_cancel("a1") == {"type": "approve_cancel", "id": "a1"}
    assert wire.encode_line(request).endswith('"한글"}\n'.encode())
    assert wire.ws_url("https://app.example.com/", "/computer/v1/connect") == (
        "wss://app.example.com/computer/v1/connect"
    )
    assert wire.ws_url("http://localhost:8020", "/computer/v1/connect") == (
        "ws://localhost:8020/computer/v1/connect"
    )
