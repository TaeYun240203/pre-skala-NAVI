import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from types import SimpleNamespace

import pytest
import pytest_asyncio
from mcp.server import Server, ServerRequestContext
from mcp.types import (
    CallToolRequestParams, CallToolResult, ImageContent, ListToolsResult,
    PaginatedRequestParams, TextContent, Tool,
)
from starlette.applications import Starlette

from harness.adapters.mcp import McpServer, McpUnavailable, ToolResult, backend_server
from harness.fakes import backend, chat_mcp
from harness.fakes.runtime import serve_app
from harness.tools import ToolNameClash, ToolRegistry, ToolSpec

PIXEL = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
BOUND = 10


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables() -> None:
    """These tests use no database; override the conftest cleanup."""


def context(user_id: str = "u_1") -> SimpleNamespace:
    return SimpleNamespace(user_id=user_id, run_id="r_1", anchor_trigger_id="t_1", trigger_ids=["t_1"], triggers=[])


@asynccontextmanager
async def backend_url(token: str = "t1") -> AsyncIterator[str]:
    async with serve_app(backend.create_app(internal_token=token), port=0) as url:
        yield url + "/mcp"


def probe_app(release: asyncio.Event, drop: dict | None = None) -> Starlette:
    tools = [Tool(name=name, input_schema={"type": "object"}) for name in ("hang", "picture")]

    async def list_tools(ctx: ServerRequestContext, params: PaginatedRequestParams | None) -> ListToolsResult:
        return ListToolsResult(tools=tools)

    async def call_tool(ctx: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
        if params.name == "hang":
            await release.wait()
        return CallToolResult(content=[
            TextContent(type="text", text="a pixel"),
            ImageContent(type="image", data=PIXEL, mime_type="image/png"),
        ])

    server = Server("probe", on_list_tools=list_tools, on_call_tool=call_tool)
    app = server.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True)
    if drop is None:
        return app

    async def dropping(scope, receive, send) -> None:
        if scope["type"] == "http" and drop["on"]:
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"application/json")]})
            raise RuntimeError("connection dropped mid-body")
        await app(scope, receive, send)
    return dropping


async def test_header_is_set_per_user() -> None:
    # Given one backend and one chat server. When two users call in their own sessions.
    async with backend_url() as url, serve_app(chat_mcp.create_app(), port=0) as chat_base:
        server = backend_server(url, "t1")
        chat = McpServer("chat", chat_base + "/chat/mcp", timeout_s=5)
        names = {}
        for user in ("u_1", "u_2"):
            async with server.session(user) as session:
                names[user] = (await session.call_tool("profile_get", {})).data["name"]
        async with chat.session("u_1") as first, chat.session("u_2") as second:
            await first.call_tool("send_chat", {"text": "only for u_1"})
            other = await second.call_tool("read_chat", {})
    # Then each request carried that user's X-User-Id.
    assert names == {"u_1": "Fake u_1", "u_2": "Fake u_2"}
    assert other.data == {"messages": []}


async def test_internal_token_header_sent_to_backend() -> None:
    # Given a backend requiring token t1. When the configured token is t1. Then calls are admitted.
    async with backend_url("t1") as url, backend_server(url, "t1").session("u_1") as session:
        result = await session.call_tool("profile_get", {})
    assert not result.is_error and result.data["name"] == "Fake u_1"
    assert backend_server(url, None).extra_headers == {}


async def test_structured_result_is_parsed() -> None:
    async with backend_url() as url, backend_server(url, "t1").session("u_3") as session:
        result = await session.call_tool("calendar_list_events", {"days_ahead": 2})
    assert result.is_error is False and result.images == []
    assert result.data["events"][0]["id"] == "event-u_3-1"
    assert '"event-u_3-1"' in result.text
    assert ToolResult(**asdict(result)) == result


async def test_tool_error_is_returned_not_raised() -> None:
    # Given a foreign mail id and a malformed argument. When dispatching through the registry.
    async with backend_url() as url, backend_server(url, "t1").session("u_1") as session:
        registry = ToolRegistry()
        await registry.add_server(session)
        foreign = await registry.dispatch(context(), "gmail_read", {"message_id": "mail-u_2-1"})
        malformed = await registry.dispatch(context(), "calendar_list_events", {"limit": "many"})
    # Then the server's own error reaches the caller as a result.
    assert foreign.is_error and foreign.text.startswith("google_error:") and foreign.data is None
    assert malformed.is_error and not malformed.text.startswith("internal:") and "limit" in malformed.text


async def test_http_401_becomes_internal_error() -> None:
    # Given a backend requiring a token. When the harness has none.
    async with backend_url("t1") as url, backend_server(url, None).session("u_1") as session:
        result = await session.call_tool("profile_get", {})
        with pytest.raises(McpUnavailable, match="401"):
            await session.list_tools()
    # Then the call is an internal error naming the HTTP status.
    assert result.is_error and result.text.startswith("internal:") and "401" in result.text


async def test_connection_refused_is_internal_error() -> None:
    # Given nothing listening on port 1. When calling. Then the result is internal, not raised.
    async with McpServer("chat", "http://127.0.0.1:1/mcp", timeout_s=5).session("u_1") as session:
        result = await asyncio.wait_for(session.call_tool("send_chat", {"text": "hi"}), BOUND)
    assert result.is_error and result.text.startswith("internal:") and "ConnectError" in result.text


async def test_unknown_tool_is_rejected() -> None:
    calls = []

    async def handler(ctx, args, *, conn=None) -> ToolResult:
        calls.append(args)
        return ToolResult()

    registry = ToolRegistry()
    registry.add(ToolSpec("memory_add", "", {"type": "object", "properties": {}}, handler))
    result = await registry.dispatch(context(), "memory_ad", {})
    bad_args = await registry.dispatch(context(), "memory_add", "not an object")
    assert result.is_error and result.text.startswith("unknown_tool:")
    assert bad_args.is_error and bad_args.text.startswith("bad_argument:")
    assert calls == []


async def test_name_clash_raises() -> None:
    async def handler(ctx, args, *, conn=None) -> ToolResult:
        return ToolResult()

    spec = ToolSpec("send_chat", "", {"type": "object"}, handler)
    registry = ToolRegistry()
    registry.add(spec)
    with pytest.raises(ToolNameClash):
        registry.add(spec)
    async with serve_app(chat_mcp.create_app(), port=0) as base:
        async with McpServer("chat", base + "/chat/mcp", timeout_s=5).session("u_1") as session:
            with pytest.raises(ToolNameClash):
                await registry.copy().add_server(session)


async def test_remote_tools_keep_server_names() -> None:
    async with backend_url() as url, backend_server(url, "t1").session("u_1") as session:
        registry = ToolRegistry()
        names = await registry.add_server(session)
    assert sorted(names) == [
        "calendar_create_event", "calendar_delete_event", "calendar_list_events", "calendar_update_event",
        "gmail_create_draft", "gmail_read", "gmail_search", "gmail_send_draft", "profile_get",
    ]
    assert {tool["name"] for tool in registry.model_tools()} == set(names)
    calendar = registry.get("calendar_list_events")
    assert calendar.server == "backend" and calendar.journal is False


async def test_model_never_supplies_user_id_or_hidden_args() -> None:
    # Given a tool whose trigger_id and user_id are harness-owned.
    received = []

    async def handler(ctx, args, *, conn=None) -> ToolResult:
        received.append((ctx.user_id, args))
        return ToolResult(data={"ok": True})

    schema = {"type": "object", "properties": {"text": {"type": "string"}, "trigger_id": {"type": "string"},
              "user_id": {"type": "string"}}, "required": ["text", "trigger_id", "user_id"]}
    registry = ToolRegistry()
    registry.add(ToolSpec("send_chat", "Send.", schema, handler, visible_args=frozenset({"text"})))
    # When the model sees the tools and calls with forged values.
    [tool] = registry.model_tools()
    await registry.dispatch(context("u_9"), "send_chat", {"text": "hi", "trigger_id": "t_x", "user_id": "u_2", "extra": 1})
    # Then only visible arguments are shown, and forged ones never reach the handler.
    assert tool == {"name": "send_chat", "description": "Send.", "parameters": {
        "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}
    assert schema["required"] == ["text", "trigger_id", "user_id"]
    assert received == [("u_9", {"text": "hi", "extra": 1})]


async def test_handler_exception_becomes_internal_error() -> None:
    async def handler(ctx, args, *, conn=None) -> ToolResult:
        raise RuntimeError("store down")

    registry = ToolRegistry()
    registry.add(ToolSpec("schedule_list", "", {"type": "object"}, handler, journal=True))
    result = await registry.dispatch(context(), "schedule_list", {})
    assert result.is_error and result.text.startswith("internal:")


async def test_hung_call_times_out_and_session_survives() -> None:
    # Given a tool that never answers. When the per-call limit passes.
    release = asyncio.Event()
    async with serve_app(probe_app(release), port=0) as base:
        try:
            async with McpServer("probe", base + "/mcp", timeout_s=5).session("u_1") as session:
                hung = await asyncio.wait_for(session.call_tool("hang", {}, timeout_s=0.5), BOUND)
                picture = await asyncio.wait_for(session.call_tool("picture", {}), BOUND)
        finally:
            release.set()
    # Then the call ends as an internal error and the session still serves image blocks.
    assert hung.is_error and hung.text.startswith("internal:") and "timed out" in hung.text
    assert picture.text == "a pixel" and picture.images == [{"data": PIXEL, "mime_type": "image/png"}]


async def test_hung_call_on_default_timeout_keeps_session() -> None:
    # Given a hung tool called through dispatch with only the server's default limit.
    release = asyncio.Event()
    async with serve_app(probe_app(release), port=0) as base:
        try:
            async with McpServer("probe", base + "/mcp", timeout_s=1).session("u_1") as session:
                registry = ToolRegistry()
                await registry.add_server(session)
                hung = await asyncio.wait_for(registry.dispatch(context(), "hang", {}), BOUND)
                after = await asyncio.wait_for(registry.dispatch(context(), "picture", {}), BOUND)
        finally:
            release.set()
    # Then the call is internal, the same session serves the next call and nothing escapes it.
    assert hung.is_error and hung.text.startswith("internal:") and "timed out after 1s" in hung.text
    assert not after.is_error and after.text == "a pixel"


async def test_call_override_above_server_default_is_not_cut_short() -> None:
    # Given a server default of 0.3 s. When one call is allowed 10 s and is held until released.
    release = asyncio.Event()
    async with serve_app(probe_app(release), port=0) as base:
        async with McpServer("probe", base + "/mcp", timeout_s=0.3).session("u_1") as session:
            held = asyncio.create_task(session.call_tool("hang", {}, timeout_s=10))
            try:
                done, _ = await asyncio.wait({held}, timeout=1)
                assert not done, held.result()
            finally:
                release.set()
            slow = await asyncio.wait_for(held, BOUND)
            after = await asyncio.wait_for(session.call_tool("picture", {}), BOUND)
    # Then it outlived the server default, and neither the call limit nor the HTTP client cut it short.
    assert not slow.is_error and slow.text == "a pixel"
    assert not after.is_error


async def test_dropped_connection_is_internal_error_and_session_survives() -> None:
    # Given a server that drops one response mid-body.
    drop = {"on": False}
    async with serve_app(probe_app(asyncio.Event(), drop), port=0) as base:
        async with McpServer("probe", base + "/mcp", timeout_s=5).session("u_1") as session:
            drop["on"] = True
            dropped = await asyncio.wait_for(session.call_tool("picture", {}), BOUND)
            drop["on"] = False
            after = await asyncio.wait_for(session.call_tool("picture", {}), BOUND)
    # Then that call is internal and the next one in the same session succeeds.
    assert dropped.is_error and dropped.text.startswith("internal:") and "unreachable" in dropped.text
    assert not after.is_error and after.text == "a pixel"
