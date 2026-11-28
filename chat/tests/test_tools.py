import dataclasses
import json
import re
from datetime import timedelta

from conftest import INTERNAL_TOKEN, mcp_call, mcp_list, mcp_request, send

from app import messages, state
from app.timeutil import now

AT_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}\+09:00$")


def say(client, user_id, arguments):
    return mcp_call(client, user_id, "send_chat", arguments)


def read(client, user_id, arguments):
    return mcp_call(client, user_id, "read_chat", arguments)


def read_ids(client, user_id, arguments):
    result = read(client, user_id, arguments)
    assert result["isError"] is False
    return [message["id"] for message in result["structuredContent"]["messages"]]


def error_text(result):
    assert result["isError"] is True
    assert "structuredContent" not in result
    return result["content"][0]["text"]


def history(client, user_id):
    response = client.get("/chat/v1/messages", headers={"X-User-Id": user_id})
    return response.json()["messages"]


def test_t1_tool_list(client):
    assert sorted(mcp_list(client)) == ["read_chat", "send_chat", "set_navi_state"]


def test_t2_send_chat(client):
    result = say(client, "u_1", {"text": "안녕하세요"})
    assert result["isError"] is False
    structured = result["structuredContent"]
    assert set(structured) == {"id", "at"}
    assert AT_PATTERN.match(structured["at"])
    assert json.loads(result["content"][0]["text"]) == structured
    assert [message["role"] for message in history(client, "u_1")] == ["agent"]


def test_t3_missing_user(client):
    for name in ("send_chat", "read_chat"):
        for user_id in (None, "", "user1", "u_0"):
            result = mcp_call(client, user_id, name, {"text": "안녕"} if name == "send_chat" else {})
            assert error_text(result).startswith("missing_user:")


def test_t4_argument_errors(client):
    cases = [
        ({}, "empty_text:"),
        ({"text": "   "}, "empty_text:"),
        ({"text": "가" * 2001}, "text_too_long:"),
        ({"text": "고르세요", "buttons": ["1", "2", "3", "4", "5"]}, "bad_buttons:"),
    ]
    for arguments, prefix in cases:
        assert error_text(say(client, "u_1", arguments)).startswith(prefix)


def test_t5_dedupe(client):
    first = say(client, "u_1", {"text": "안녕", "dedupe_key": "t_9-1"})["structuredContent"]
    again = say(client, "u_1", {"text": "안녕", "dedupe_key": "t_9-1"})["structuredContent"]
    assert again["id"] == first["id"]
    conflict = say(client, "u_1", {"text": "다른 말", "dedupe_key": "t_9-1"})
    assert error_text(conflict).startswith("dedupe_conflict:")


def test_t6_stream_receives_agent_message(client):
    with client.websocket_connect("/chat/v1/stream", headers={"X-User-Id": "u_1"}) as ws:
        ws.receive_json()
        say(client, "u_1", {"text": "고를까요?", "buttons": ["네", "아니요"], "notify": "silent"})
        frame = ws.receive_json()
        assert frame["type"] == "message"
        assert frame["message"]["buttons"] == ["네", "아니요"]
        assert frame["message"]["notify"] == "silent"
        assert frame["message"]["panel"] is None


def test_panel_reaches_app_and_is_validated(client):
    with client.websocket_connect("/chat/v1/stream", headers={"X-User-Id": "u_1"}) as ws:
        ws.receive_json()
        say(client, "u_1", {"text": "삼성전자 차트를 띄웠어요.", "notify": "silent", "panel": "monitor"})
        assert ws.receive_json()["message"]["panel"] == "monitor"
    assert error_text(say(client, "u_1", {"text": "차트", "panel": "browser"})).startswith("bad_argument:")


def test_t7_read_chat_default(client):
    for n in range(25):
        say(client, "u_1", {"text": f"메시지 {n}", "buttons": ["네"]})
    messages = read(client, "u_1", {})["structuredContent"]["messages"]
    assert [message["id"] for message in messages] == list(range(6, 26))
    assert all("buttons" not in message for message in messages)


def test_t8_read_chat_conditions(client, monkeypatch):
    start = now()
    ticks = iter(range(100))
    monkeypatch.setattr(messages, "now", lambda: start + timedelta(seconds=next(ticks)))
    texts = ["apple pie", "banana", "apple juice", "cherry", "green apple"]
    ats = []
    for n, text in enumerate(texts):
        kind = "proactive" if n % 2 == 0 else "reply"
        ats.append(say(client, "u_1", {"text": text, "kind": kind})["structuredContent"]["at"])
    assert read_ids(client, "u_1", {"query": "APPLE"}) == [1, 3, 5]
    assert read_ids(client, "u_1", {"query": "app\x00le"}) == []
    assert read_ids(client, "u_1", {"kind": "proactive"}) == [1, 3, 5]
    assert read_ids(client, "u_1", {"before": 3}) == [1, 2]
    assert read_ids(client, "u_1", {"from_at": ats[1], "to_at": ats[3]}) == [2, 3]


def test_t9_from_at_needs_timezone(client):
    result = read(client, "u_1", {"from_at": "2026-11-28T12:00:00"})
    assert error_text(result).startswith("bad_argument:")


def test_t10_user_message_is_last(client):
    say(client, "u_1", {"text": "무엇을 도와 드릴까요?"})
    sent = send(client, "u_1", "알람 알려 줘", "c1").json()["message"]
    messages = read(client, "u_1", {})["structuredContent"]["messages"]
    assert messages[-1]["id"] == sent["id"]
    assert messages[-1]["text"] == "알람 알려 줘"


def test_t11_cloudfront_blocked(client):
    headers, body = mcp_request("send_chat", {"text": "안녕"}, "u_1")
    blocked = client.post("/chat/mcp", headers={**headers, "X-Amz-Cf-Id": "abc"}, json=body)
    assert blocked.status_code == 404
    assert blocked.content == b""
    assert history(client, "u_1") == []
    allowed = client.post("/chat/mcp", headers=headers, json=body)
    assert allowed.status_code == 200
    assert len(history(client, "u_1")) == 1


def test_t12_get_rejected(client):
    response = client.get("/chat/mcp")
    assert response.status_code == 405
    assert response.content == b""


def _without_token(headers):
    return {k: v for k, v in headers.items() if k != "X-Internal-Token"}


def test_mcp_accepts_internal_token(client):
    assert sorted(mcp_list(client)) == ["read_chat", "send_chat", "set_navi_state"]


def test_mcp_rejects_missing_token(client):
    headers, body = mcp_request("send_chat", {"text": "안녕"}, "u_1")
    response = client.post("/chat/mcp", headers=_without_token(headers), json=body)
    assert response.status_code == 401
    assert response.json() == {"detail": "internal_token_required"}
    assert history(client, "u_1") == []


def test_mcp_rejects_wrong_token(client):
    headers, body = mcp_request("send_chat", {"text": "안녕"}, "u_1")
    for wrong in ("nope", INTERNAL_TOKEN + "x", ""):
        response = client.post(
            "/chat/mcp", headers={**headers, "X-Internal-Token": wrong}, json=body
        )
        assert response.status_code == 401
    assert history(client, "u_1") == []


def test_mcp_rejects_duplicate_token(client):
    headers, body = mcp_request("send_chat", {"text": "안녕"}, "u_1")
    pairs = list(_without_token(headers).items())
    pairs += [("X-Internal-Token", INTERNAL_TOKEN), ("X-Internal-Token", INTERNAL_TOKEN)]
    response = client.post("/chat/mcp", headers=pairs, json=body)
    assert response.status_code == 401
    assert history(client, "u_1") == []


def test_mcp_rejects_when_unconfigured(client, monkeypatch):
    monkeypatch.setattr(
        state, "settings", dataclasses.replace(state.settings, internal_token=None)
    )
    headers, body = mcp_request("send_chat", {"text": "안녕"}, "u_1")
    for sent in (headers, _without_token(headers)):
        assert client.post("/chat/mcp", headers=sent, json=body).status_code == 401
    assert history(client, "u_1") == []


def test_health_needs_no_token(client):
    assert client.get("/chat/health").status_code == 200


def test_navi_state_is_user_scoped_and_ephemeral(client):
    headers = {"X-User-Id": "u_1"}

    def set_state(name, user="u_1"):
        return mcp_call(client, user, "set_navi_state", {"state": name})

    with client.websocket_connect("/chat/v1/stream", headers=headers) as ws:
        initial = ws.receive_json()["navi_state"]
        assert set_state("working", "u_2")["isError"] is False
        assert client.get("/chat/v1/navi-state", headers=headers).json() == initial
        assert set_state("invalid")["isError"] is True
        assert set_state("idle", None)["isError"] is True
        latest = set_state("thinking")["structuredContent"]
        assert latest["state"] == "thinking" and latest["revision"] > initial["revision"]
        assert ws.receive_json() == {"type": "navi_state", **latest}
        assert set_state("thinking")["structuredContent"] == latest
        final = set_state("needs_input")["structuredContent"]
        assert ws.receive_json() == {"type": "navi_state", **final}
    with client.websocket_connect("/chat/v1/stream", headers=headers) as reconnected:
        assert reconnected.receive_json()["navi_state"] == final
    assert history(client, "u_1") == []
    assert client.post("/chat/v1/reset", headers=headers, json={"confirm": "u_1"}).status_code == 200
    restored = client.get("/chat/v1/navi-state", headers=headers).json()
    assert restored["state"] == "idle" and restored["revision"] > final["revision"]


def test_success_returns_to_idle(client, monkeypatch):
    monkeypatch.setattr("app.realtime.SUCCESS_SECONDS", 0.02)
    with client.websocket_connect("/chat/v1/stream", headers={"X-User-Id": "u_1"}) as ws:
        ws.receive_json()
        win = mcp_call(client, "u_1", "set_navi_state", {"state": "success"})["structuredContent"]
        assert ws.receive_json() == {"type": "navi_state", **win}
        idle = ws.receive_json()
        assert idle["state"] == "idle" and idle["revision"] > win["revision"]
