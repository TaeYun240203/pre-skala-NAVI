"""Per-user in-memory chat partner over real Streamable HTTP."""

import argparse
import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import uvicorn
from mcp import MCPError
from mcp.server import Server, ServerRequestContext
from mcp.types import (
    INVALID_PARAMS, CallToolRequestParams, CallToolResult, ListToolsResult,
    PaginatedRequestParams, Tool,
)
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from harness.fakes.chat_models import Message, ReadChat, SendChat, SetNaviState, UserMessage
from harness.fakes.mcp_results import failure, success

logger = logging.getLogger(__name__)


def now() -> datetime:
    return datetime.now(timezone(timedelta(hours=9)))


def create_app(clock: Callable[[], datetime] = now) -> Starlette:
    """Build isolated state; the clock is injectable for time-window tests."""
    messages: dict[str, list[Message]] = {}
    dedupe: dict[tuple[str, str], Message] = {}
    pressed: set[tuple[str, int]] = set()
    navi_states: dict[str, dict] = {}
    tools = [
        Tool(name="set_navi_state", description="Express the current Navi state.", input_schema=SetNaviState.model_json_schema()),
        Tool(name="send_chat", description="Send one chat message.", input_schema=SendChat.model_json_schema()),
        Tool(name="read_chat", description="Read chat history.", input_schema=ReadChat.model_json_schema()),
    ]

    async def list_tools(ctx: ServerRequestContext, params: PaginatedRequestParams | None) -> ListToolsResult:
        return ListToolsResult(tools=tools)

    def send(user_id: str, args: SendChat) -> CallToolResult:
        if args.dedupe_key is not None and (user_id, args.dedupe_key) in dedupe:
            original = dedupe[(user_id, args.dedupe_key)]
            if original.text != args.text:
                return failure("dedupe_conflict", "The key already belongs to another text.")
            return success({"id": original.id, "at": original.at})
        history = messages.setdefault(user_id, [])
        message = Message(
            id=len(history) + 1, role="agent", at=clock().isoformat(timespec="milliseconds"),
            **args.model_dump(),
        )
        history.append(message)
        if args.dedupe_key is not None:
            dedupe[(user_id, args.dedupe_key)] = message
        return success({"id": message.id, "at": message.at})

    def read(user_id: str, args: ReadChat) -> CallToolResult:
        selected = [
            message for message in messages.get(user_id, [])
            if (args.before is None or message.id < args.before)
            and (args.query is None or args.query.casefold() in message.text.casefold())
            and (args.kind is None or message.kind == args.kind)
            and (args.from_at is None or datetime.fromisoformat(message.at) >= args.from_at)
            and (args.to_at is None or datetime.fromisoformat(message.at) < args.to_at)
        ][-max(1, min(100, args.limit)):]
        return success({"messages": [
            message.model_dump(exclude_none=True, exclude={"buttons", "notify", "panel", "dedupe_key", "trigger_id"})
            for message in selected
        ]})

    async def call_tool(ctx: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
        if params.name not in {"send_chat", "read_chat", "set_navi_state"}:
            raise MCPError(INVALID_PARAMS, f"Unknown tool: {params.name}")
        user_id = ctx.request.headers.get("X-User-Id", "").strip() if ctx.request else ""
        if not user_id:
            return failure("missing_user", "X-User-Id is required.")
        try:
            encoded = json.dumps(params.arguments or {})
            if params.name == "set_navi_state":
                value = SetNaviState.model_validate_json(encoded).state
                last = navi_states.get(user_id, {"state": "idle", "revision": 0})
                if last["state"] != value:
                    last = navi_states[user_id] = {"state": value, "revision": last["revision"] + 1}
                return success(last)
            if params.name == "send_chat":
                return send(user_id, SendChat.model_validate_json(encoded))
            return read(user_id, ReadChat.model_validate_json(encoded))
        except ValidationError as error:
            problem = error.errors()[0]
            code = "bad_argument"
            if problem["loc"][0] == "buttons":
                code = "bad_buttons"
            if problem["loc"][0] == "text" and problem["type"] in {"missing", "string_too_short"}:
                code = "empty_text"
            if problem["loc"][0] == "text" and problem["type"] == "string_too_long":
                code = "text_too_long"
            return failure(code, problem["msg"])
        except Exception:
            logger.exception("Fake chat tool execution failed")
            return failure("internal", "Chat storage failed.")

    async def get_navi(request: Request) -> JSONResponse:
        return JSONResponse(navi_states.get(request.query_params.get("user_id", ""), {"state": "idle", "revision": 0}))

    async def get_messages(request: Request) -> JSONResponse:
        user_id = request.query_params.get("user_id", "")
        return JSONResponse({"messages": [
            message.model_dump(exclude_none=True) for message in messages.get(user_id, [])
        ]})

    async def user_message(request: Request) -> JSONResponse:
        try:
            args = UserMessage.model_validate_json(await request.body())
        except ValidationError:
            return JSONResponse({"detail": "Invalid user message."}, status_code=422)
        history = messages.setdefault(args.user_id, [])
        if args.source == "button":
            proposal = next((message for message in history if message.role == "agent" and message.id == args.reply_to), None)
            if (proposal is None or args.text not in (proposal.buttons or [])
                    or (args.user_id, proposal.id) in pressed):
                return JSONResponse({"detail": "Button is not active."}, status_code=409)
            pressed.add((args.user_id, proposal.id))
        message = Message(
            id=len(history) + 1, role="user", text=args.text, source=args.source,
            reply_to=args.reply_to if args.source == "button" else None,
            at=(args.at or clock()).isoformat(timespec="milliseconds"),
        )
        history.append(message)
        return JSONResponse({"id": message.id, "at": message.at})

    server = Server("fake-chat", on_list_tools=list_tools, on_call_tool=call_tool)
    return server.streamable_http_app(
        streamable_http_path="/chat/mcp", stateless_http=True, json_response=True,
        custom_starlette_routes=[
            Route("/_test/navi-state", get_navi),
            Route("/_test/messages", get_messages),
            Route("/_test/user_message", user_message, methods=["POST"]),
        ],
    )


app = create_app()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    uvicorn.run(app, host="127.0.0.1", port=parser.parse_args().port)
