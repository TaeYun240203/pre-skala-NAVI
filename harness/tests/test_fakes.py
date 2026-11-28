import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timedelta
from functools import partial
from urllib.parse import urlsplit

import httpx2
import pytest
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from pydantic import TypeAdapter

from harness.adapters.llm import LLMReply, ToolCall
from harness.fakes import backend, chat_mcp, scripted_llm
from harness.fakes.runtime import serve_app as live_app
from harness.fakes.scripted_llm import ScriptedLLM

serve_app = partial(live_app, port=0)


@asynccontextmanager
async def connect(url: str, user: str | None = "u_1", token: str | None = None) -> AsyncIterator[Client]:
    headers = {"X-User-Id": user} if user is not None else {}
    if token is not None:
        headers["X-Internal-Token"] = token
    async with httpx2.AsyncClient(headers=headers, timeout=5, trust_env=False) as http:
        async with Client(streamable_http_client(url, http_client=http)) as client:
            yield client


async def test_send_chat_returns_id_and_at() -> None:
    # Given an empty user's history. When sending a message.
    async with serve_app(chat_mcp.create_app()) as url, connect(url + "/chat/mcp") as chat:
        result = await chat.call_tool("send_chat", {"text": "hello", "buttons": ["yes"]})
    # Then both wire representations contain the same persisted receipt.
    assert not result.is_error
    assert result.structured_content["id"] == 1
    assert datetime.fromisoformat(result.structured_content["at"]).utcoffset() == timedelta(hours=9)
    assert json.loads(result.content[0].text) == result.structured_content


async def test_same_dedupe_key_same_text_returns_first_id() -> None:
    # Given an already delivered keyed message.
    async with serve_app(chat_mcp.create_app()) as url:
        async with connect(url + "/chat/mcp") as chat:
            first = await chat.call_tool("send_chat", {"text": "hello", "dedupe_key": "t_1-1"})
        # When a fresh HTTP session replays it with different non-text metadata.
        async with connect(url + "/chat/mcp") as replay:
            result = await replay.call_tool("send_chat", {"text": "hello", "dedupe_key": "t_1-1", "kind": "proactive"})
            history = await replay.call_tool("read_chat", {})
    # Then the first receipt wins and only one message is stored.
    assert result.structured_content == first.structured_content
    assert len(history.structured_content["messages"]) == 1


async def test_same_dedupe_key_other_text_is_dedupe_conflict() -> None:
    # Given an existing key. When reusing it for different text.
    async with serve_app(chat_mcp.create_app()) as url, connect(url + "/chat/mcp") as chat:
        await chat.call_tool("send_chat", {"text": "first", "dedupe_key": "same"})
        result = await chat.call_tool("send_chat", {"text": "second", "dedupe_key": "same"})
        history = await chat.call_tool("read_chat", {})
    # Then the error is readable without overwriting the original.
    assert result.is_error and result.content[0].text.startswith("dedupe_conflict:")
    assert [m["text"] for m in history.structured_content["messages"]] == ["first"]


@pytest.mark.parametrize("user", [None, ""])
@pytest.mark.parametrize("tool", ["send_chat", "read_chat"])
async def test_missing_user_header_is_error(user: str | None, tool: str) -> None:
    # Given no usable user header. When a tool is called.
    async with serve_app(chat_mcp.create_app()) as url, connect(url + "/chat/mcp", user) as client:
        result = await client.call_tool(tool, {"text": "hello"} if tool == "send_chat" else {})
    # Then missing identity is a tool error, not a transport failure.
    assert result.is_error and result.content[0].text.startswith("missing_user:")


@pytest.mark.parametrize(("args", "code"), [
    ({}, "empty_text"), ({"text": ""}, "empty_text"), ({"text": "a" * 2001}, "text_too_long"),
    ({"text": "ok", "buttons": ["x"] * 5}, "bad_buttons"),
    ({"text": "ok", "buttons": [""]}, "bad_buttons"),
    ({"text": "ok", "buttons": ["a" * 21]}, "bad_buttons"),
    ({"text": "ok", "buttons": "yes"}, "bad_buttons"),
    ({"text": "ok", "kind": "user"}, "bad_argument"),
    ({"text": "ok", "notify": "loud"}, "bad_argument"),
    ({"text": "ok", "dedupe_key": ""}, "bad_argument"),
    ({"text": "ok", "dedupe_key": "x" * 101}, "bad_argument"),
    ({"text": "ok", "user_id": "u_2"}, "bad_argument"),
])
async def test_send_chat_rejects_malformed_input(args: dict, code: str) -> None:
    # Given malformed arguments. When sending them through MCP.
    async with serve_app(chat_mcp.create_app()) as url, connect(url + "/chat/mcp") as chat:
        result = await chat.call_tool("send_chat", args)
        history = await chat.call_tool("read_chat", {})
    # Then the contract's error code is returned and nothing is stored.
    assert result.is_error and result.content[0].text.startswith(code + ":")
    assert history.structured_content == {"messages": []}


async def test_users_have_separate_ids_state_and_dedupe() -> None:
    # Given u_1's delivery. When u_2 uses the same key for other text.
    async with serve_app(chat_mcp.create_app()) as url:
        async with connect(url + "/chat/mcp") as chat:
            await chat.call_tool("send_chat", {"text": "private", "dedupe_key": "key"})
        async with connect(url + "/chat/mcp", "u_2") as other:
            result = await other.call_tool("send_chat", {"text": "other", "dedupe_key": "key"})
            history = await other.call_tool("read_chat", {})
    # Then u_2 starts at 1 and cannot read u_1's message.
    assert not result.is_error and result.structured_content["id"] == 1
    assert [m["text"] for m in history.structured_content["messages"]] == ["other"]


@pytest.mark.parametrize(("args", "ids"), [
    ({}, [1, 2, 3, 4]), ({"limit": 2}, [3, 4]), ({"before": 3}, [1, 2]),
    ({"query": "ALArm"}, [1, 3]), ({"query": "missing"}, []),
    ({"query": "al arm"}, []), ({"query": "alarm", "limit": 1}, [3]),
    ({"query": "alarm", "before": 3}, [1]), ({"kind": "proactive"}, [2, 4]),
    ({"limit": -4}, [4]), ({"limit": 300}, [1, 2, 3, 4]),
    ({"from_at": "2026-11-28T10:01:00+09:00", "to_at": "2026-11-28T10:03:00+09:00"}, [2, 3]),
    ({"from_at": "2026-11-28T01:01:00Z", "to_at": "2026-11-28T01:03:00Z"}, [2, 3]),
])
async def test_read_chat_orders_old_to_new(args: dict, ids: list[int]) -> None:
    # Given deterministic messages across four minutes.
    times = iter(datetime.fromisoformat(f"2026-11-28T10:0{i}:00+09:00") for i in range(4))
    async with serve_app(chat_mcp.create_app(lambda: next(times))) as url, connect(url + "/chat/mcp") as client:
        for index in range(4):
            await client.call_tool("send_chat", {"text": "Alarm" if index % 2 == 0 else "Meeting",
                "kind": "reply" if index % 2 == 0 else "proactive", "buttons": ["yes"]})
        # When selecting a page. Then filtering precedes limiting and order stays ascending.
        result = await client.call_tool("read_chat", args)
    assert [m["id"] for m in result.structured_content["messages"]] == ids
    assert all("buttons" not in m for m in result.structured_content["messages"])


@pytest.mark.parametrize("args", [{"kind": "user"}, {"from_at": "yesterday"}, {"to_at": "2026-11-28"}, {"limit": True}])
async def test_read_chat_rejects_bad_arguments(args: dict) -> None:
    # Given invalid filters. When reading. Then the error is a tool result.
    async with serve_app(chat_mcp.create_app()) as url, connect(url + "/chat/mcp") as chat:
        result = await chat.call_tool("read_chat", args)
    assert result.is_error and result.content[0].text.startswith("bad_argument:")


async def test_unknown_tool_is_protocol_error() -> None:
    # Given an unknown name. When calling. Then JSON-RPC rejects it.
    async with serve_app(chat_mcp.create_app()) as url, connect(url + "/chat/mcp") as chat:
        with pytest.raises(MCPError) as error:
            await chat.call_tool("absent", {})
    assert error.value.code == -32602


async def test_chat_storage_failure_is_internal() -> None:
    # Given a failed storage clock. When sending. Then the failure is an MCP tool error.
    def broken_clock() -> datetime:
        raise RuntimeError("Clock unavailable")
    async with serve_app(chat_mcp.create_app(broken_clock)) as url, connect(url + "/chat/mcp") as client:
        result = await client.call_tool("send_chat", {"text": "hello"})
        history = await client.call_tool("read_chat", {})
    assert result.is_error and result.content[0].text.startswith("internal:")
    assert history.structured_content == {"messages": []}


async def test_read_chat_clamps_upper_limit() -> None:
    # Given more than 100 stored messages. When requesting 300. Then only the latest 100 return.
    async with serve_app(chat_mcp.create_app()) as url, connect(url + "/chat/mcp") as client:
        for index in range(101):
            await client.call_tool("send_chat", {"text": str(index)})
        result = await client.call_tool("read_chat", {"limit": 300})
    assert [m["id"] for m in result.structured_content["messages"]] == list(range(2, 102))


async def test_unicode_limits_and_test_message_routes() -> None:
    # Given Unicode text at the limit and full delivery metadata.
    async with serve_app(chat_mcp.create_app()) as url, connect(url + "/chat/mcp") as chat:
        result = await chat.call_tool("send_chat", {"text": "\uac00" * 2000, "buttons": ["yes"],
            "kind": "proactive", "notify": "silent", "trigger_id": "t_1", "dedupe_key": "t_1-1"})
        async with httpx2.AsyncClient(base_url=url, timeout=5) as http:
            # When a typed user message is stored. Then it shares the per-user sequence.
            response = await http.post("/_test/user_message", json={"user_id": "u_1", "text": "hello"})
            stored = (await http.get("/_test/messages", params={"user_id": "u_1"})).json()["messages"]
    assert not result.is_error and response.json()["id"] == 2
    assert stored[0]["trigger_id"] == "t_1" and stored[0]["notify"] == "silent"
    assert stored[1]["source"] == "typed"


@pytest.mark.parametrize("new_agent", [False, True])
async def test_buttons_follow_latest_agent_and_are_single_use(new_agent: bool) -> None:
    # Given a button followed by a typed user message, optionally superseded by another agent message.
    async with serve_app(chat_mcp.create_app()) as url, connect(url + "/chat/mcp") as chat:
        await chat.call_tool("send_chat", {"text": "question", "buttons": ["yes"]})
        async with httpx2.AsyncClient(base_url=url, timeout=5) as http:
            await http.post("/_test/user_message", json={"user_id": "u_1", "text": "typed"})
            if new_agent:
                await chat.call_tool("send_chat", {"text": "new"})
            # When pressing the old button. Then only the still-current button can be consumed once.
            body = {"user_id": "u_1", "text": "yes", "source": "button", "reply_to": 1}
            response = await http.post("/_test/user_message", json=body)
            assert response.status_code == (409 if new_agent else 200)
            assert (await http.post("/_test/user_message", json=body)).status_code == 409
            history = (await chat.call_tool("read_chat", {})).structured_content["messages"]
            assert len(history) == 3
            if not new_agent:
                assert history[-1]["source"] == "button" and history[-1]["reply_to"] == 1
                assert "kind" not in history[-1] and "buttons" not in history[0]


@pytest.mark.parametrize("token", [None, "Basic token-u_1", "Bearer wrong", "Bearer token-", "Bearer token-u_0", "Bearer token-u_01", "Bearer token-other"])
async def test_api_me_401_without_token(token: str | None) -> None:
    # Given invalid authorization. When requesting the account. Then a 401 detail is returned.
    async with serve_app(backend.create_app()) as url, httpx2.AsyncClient(base_url=url, timeout=5) as http:
        result = await http.get("/api/me", headers={"Authorization": token} if token else {})
    assert result.status_code == 401 and result.json()["detail"]


@pytest.mark.parametrize("user", ["u_1", "u_2"])
async def test_backend_fixtures_and_identity(user: str) -> None:
    # Given one user's authenticated backend. When reading all four tools and /api/me.
    async with serve_app(backend.create_app(internal_token="t1")) as url, connect(url + "/mcp", user, "t1") as client:
        tools = (await client.list_tools()).tools
        calendar = await client.call_tool("calendar_list_events", {})
        mail = (await client.call_tool("gmail_search", {})).structured_content["messages"][0]
        body = await client.call_tool("gmail_read", {"message_id": mail["id"]})
        profile = await client.call_tool("profile_get", {})
        replay = await client.call_tool("profile_get", {"user_id": "u_999"})
        async with httpx2.AsyncClient(base_url=url, timeout=5) as http:
            me = (await http.get("/api/me", headers={"Authorization": f"Bearer token-{user}"})).json()
    # Then schemas hide user identity and fixtures retain the documented fields.
    assert {t.name for t in tools} == {
        "calendar_list_events", "gmail_search", "gmail_read", "profile_get",
        "calendar_create_event", "calendar_update_event", "calendar_delete_event", "gmail_create_draft", "gmail_send_draft",
    }
    assert all("user_id" not in t.input_schema["properties"] for t in tools)
    assert set(calendar.structured_content["events"][0]) == {"id", "title", "start", "end", "all_day", "location", "by_skala"}
    assert calendar.structured_content["events"][0]["id"] == f"event-{user}-1"
    assert set(mail) == {"id", "from", "subject", "date", "snippet", "unread"}
    assert 0 < len(body.structured_content["body"]) <= 6000
    assert set(body.structured_content) == {"id", "from", "subject", "body"}
    assert me["user_id"] == user and profile.structured_content["name"] == me["name"]
    assert replay.structured_content == profile.structured_content


@pytest.mark.parametrize(("user", "tool", "args", "code"), [
    ("u_1", "calendar_list_events", {}, "google_error"),
    ("u_1", "gmail_read", {"message_id": "mail-u_2-1"}, "google_error"),
])
async def test_backend_tool_errors(user: str | None, tool: str, args: dict, code: str) -> None:
    # Given a disconnected calendar. When an invalid call is made. Then the reason survives MCP.
    async with serve_app(backend.create_app(internal_token="t1", calendar_disconnected=True)) as url, connect(url + "/mcp", user, "t1") as client:
        result = await client.call_tool(tool, args)
    assert result.is_error and result.content[0].text.startswith(code + ":")


@pytest.mark.parametrize(("configured", "tokens"), [("t1", []), ("t1", ["wrong"]), ("", [""]), ("", ["t1"]), ("t1", ["t1", "t1"])])
@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
async def test_backend_mcp_requires_internal_token(configured: str, tokens: list[str], method: str) -> None:
    async with serve_app(backend.create_app(internal_token=configured)) as url, httpx2.AsyncClient(timeout=5) as http:
        result = await http.request(method, url + "/mcp", headers=[("X-Internal-Token", token) for token in tokens], content="not JSON")
    assert result.status_code == 401 and set(result.json()) == {"detail"}


@pytest.mark.parametrize("users", [[], [""], ["u_0"], ["u_01"], ["1"], ["u_-1"], ["u_" + "1" * 20], ["u_1", "u_1"]])
async def test_backend_mcp_rejects_bad_user_id(users: list[str]) -> None:
    async with serve_app(backend.create_app(internal_token="t1")) as url, httpx2.AsyncClient(timeout=5) as http:
        result = await http.post(url + "/mcp", headers=[("X-Internal-Token", "t1"), *(("X-User-Id", user) for user in users)], content="not JSON")
    assert result.status_code == 400 and set(result.json()) == {"detail"}


@pytest.mark.parametrize(("args", "valid"), [({}, True), ({"days_ahead": 14, "days_back": 7, "limit": 50}, True), ({"days_ahead": 0, "days_back": 0, "limit": 1}, True), ({"days_ahead": 15}, False), ({"days_back": 8}, False), ({"days_ahead": -1}, False), ({"days_back": -1}, False), ({"limit": 0}, False), ({"limit": 51}, False), ({"limit": "many"}, False)])
async def test_calendar_limits_match_account(args: dict, valid: bool) -> None:
    async with serve_app(backend.create_app(internal_token="t1")) as url, connect(url + "/mcp", token="t1") as client:
        result = await client.call_tool("calendar_list_events", args)
        schema = next(tool.input_schema for tool in (await client.list_tools()).tools if tool.name == "calendar_list_events")
    assert result.is_error is not valid
    assert {key: (value["default"], value["minimum"], value["maximum"]) for key, value in schema["properties"].items()} == {"days_ahead": (1, 0, 14), "days_back": (0, 0, 7), "limit": (10, 1, 50)}


@pytest.mark.parametrize(("tool", "args", "valid"), [("gmail_search", {"query": "x" * 1024, "limit": 20}, True), ("gmail_search", {"query": "x" * 1025}, False), ("gmail_search", {"limit": 21}, False), ("gmail_search", {"limit": 0}, False), ("gmail_read", {}, False), ("gmail_read", {"message_id": ""}, False), ("gmail_read", {"message_id": "x" * 129}, False), ("gmail_read", {"message_id": "bad/id"}, False)])
async def test_gmail_limits_match_account(tool: str, args: dict, valid: bool) -> None:
    async with serve_app(backend.create_app(internal_token="t1")) as url, connect(url + "/mcp", token="t1") as client:
        result = await client.call_tool(tool, args)
    assert result.is_error is not valid
    if not valid:
        assert result.structured_content is None


async def test_scripted_llm_records_requests() -> None:
    # Given a tool reply and mutable caller history.
    reply = LLMReply("answer", [ToolCall("call-1", "send_chat", {"text": "hello"})],
        [{"type": "reasoning", "data": [1]}], 11, 7, "tool_calls")
    llm = ScriptedLLM([reply])
    messages, tools = [{"role": "user", "content": ["hello"]}], [{"name": "send_chat"}]
    # When completing and then extending the caller's history. Then the snapshot and JSON roundtrip hold.
    result = await llm.complete("system", messages, tools)
    messages[0]["content"].append("later")
    tools.clear()
    assert llm.requests[0]["messages"][0]["content"] == ["hello"]
    assert llm.requests[0]["tools"] == [{"name": "send_chat"}]
    assert TypeAdapter(LLMReply).validate_json(json.dumps(asdict(result))) == reply


async def test_scripted_llm_consumes_order_then_silence() -> None:
    # Given two replies. When consuming three. Then exhaustion is deliberate silence.
    llm = ScriptedLLM([LLMReply(text="first"), LLMReply(text="second")])
    replies = [await llm.complete("", [], []) for _ in range(3)]
    assert [r.text for r in replies] == ["first", "second", None]
    assert replies[-1].tool_calls == [] and len(llm.requests) == 3


async def test_scripted_llm_asgi_and_port_cleanup() -> None:
    # Given the HTTP facade. When completing through HTTP and shutting down.
    async with serve_app(scripted_llm.create_app([LLMReply(text="done")])) as url:
        async with httpx2.AsyncClient(base_url=url, timeout=5) as http:
            result = await http.post("/complete", json={"system": "", "messages": [], "tools": []})
            recorded = (await http.get("/_test/requests")).json()
    # Then the response was consumed, the request recorded, and its port is reusable.
    assert result.json()["text"] == "done" and len(recorded) == 1
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", urlsplit(url).port))
