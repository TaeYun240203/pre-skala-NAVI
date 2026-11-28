"""Fixed backend fixtures with per-request user identity."""

import argparse
import hmac
import hashlib
import json
import re
from datetime import date, datetime
from typing import Annotated

import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, InputRequiredResult, ToolAnnotations
from pydantic import Field, JsonValue, ValidationError
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from harness.fakes.mcp_results import failure, success
from harness.backend_tools import WRITE_TOOLS


ToolResult = Annotated[CallToolResult, dict[str, JsonValue]]
Recipient = Annotated[str, Field(min_length=3, max_length=320, pattern="@")]


class BackendMCPServer(MCPServer):
    async def call_tool(self, name: str, arguments: dict[str, JsonValue], context: Context | None = None) -> CallToolResult | InputRequiredResult:
        if name == "calendar_update_event" and any(
            key in arguments and arguments[key] is None for key in ("title", "start", "end", "all_day")
        ):
            return failure("bad_argument", "Title and event times cannot be null.")
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            if name in WRITE_TOOLS and isinstance(exc.__cause__, ValidationError):
                fields = sorted({".".join(map(str, error["loc"])) for error in exc.__cause__.errors()})
                return failure("bad_argument", "Check the arguments: " + ", ".join(fields))
            raise


def event_time_error(start: str, end: str, all_day: bool) -> CallToolResult | None:
    try:
        if all_day:
            if not all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) for value in (start, end)):
                return failure("bad_argument", "All-day events require YYYY-MM-DD dates.")
            first, last = date.fromisoformat(start), date.fromisoformat(end)
        else:
            first, last = datetime.fromisoformat(start), datetime.fromisoformat(end)
            if first.tzinfo is None or last.tzinfo is None:
                return failure("bad_argument", "Event times require a UTC offset.")
        if last <= first:
            return failure("bad_argument", "The end must follow the start; all-day end dates are exclusive.")
    except ValueError:
        return failure("bad_argument", "Check the event start and end formats.")
    return None


class InternalEndpoint:
    """Apply the account module's header checks before parsing any MCP request."""

    def __init__(self, application: ASGIApp, internal_token: str) -> None:
        self.application = application
        self.shared_key = internal_token.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = Headers(scope=scope)
        keys = headers.getlist("x-internal-token")
        owners = headers.getlist("x-user-id")
        if (not self.shared_key or len(keys) != 1
                or not hmac.compare_digest(self.shared_key, keys[0].encode())):
            response = JSONResponse({"detail": "Internal authentication is required."}, status_code=401)
        elif len(owners) != 1 or not re.fullmatch(r"u_[1-9][0-9]{0,18}", owners[0]):
            response = JSONResponse({"detail": "A valid user identifier is required."}, status_code=400)
        else:
            await self.application(scope, receive, send)
            return
        await response(scope, receive, send)


def create_app(*, internal_token: str = "", calendar_disconnected: bool = False) -> Starlette:
    """Create account-compatible tools with deterministic fixtures per user."""
    server = BackendMCPServer("fake-backend")
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False)
    write = ToolAnnotations(readOnlyHint=False, destructiveHint=False)
    destructive = ToolAnnotations(readOnlyHint=False, destructiveHint=True)
    calls: list[dict] = []

    @server.tool(annotations=read_only)
    async def profile_get(ctx: Context) -> ToolResult:
        """Read the current user's profile."""
        return success({"name": f"Fake {ctx.headers['x-user-id']}", "age": 25, "phone": None, "occupation": None})

    @server.tool(annotations=read_only)
    async def calendar_list_events(
        ctx: Context,
        days_ahead: Annotated[int, Field(ge=0, le=14)] = 1,
        days_back: Annotated[int, Field(ge=0, le=7)] = 0,
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
    ) -> ToolResult:
        """Read calendar events in the requested date window."""
        if calendar_disconnected:
            return failure("google_error", "Connect calendar read permission first.")
        return success({"now": "2026-11-28T09:10:00.000+09:00", "events": [{
            "id": f"event-{ctx.headers['x-user-id']}-1", "title": "Team meeting",
            "start": "2026-11-28T10:30:00.000+09:00", "end": "2026-11-28T12:00:00.000+09:00",
            "all_day": False, "location": "Room 301", "by_skala": False,
        }]})

    @server.tool(annotations=read_only)
    async def gmail_search(
        ctx: Context,
        query: Annotated[str, Field(max_length=1024)] = "is:unread in:inbox",
        limit: Annotated[int, Field(ge=1, le=20)] = 5,
    ) -> ToolResult:
        """Return a fixed search fixture owned by the current user."""
        user_id = ctx.headers["x-user-id"]
        return success({"messages": [{
            "id": f"mail-{user_id}-1", "from": "sender@example.test", "subject": f"Update for {user_id}",
            "date": "2026-11-28T09:00:00.000+09:00", "snippet": "The meeting is confirmed.", "unread": True,
        }]})

    @server.tool(annotations=read_only)
    async def gmail_read(
        ctx: Context,
        message_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")],
    ) -> ToolResult:
        """Read only the current user's fixed mail fixture."""
        user_id = ctx.headers["x-user-id"]
        if message_id != f"mail-{user_id}-1":
            return failure("google_error", "Google item could not be read.")
        return success({
            "id": message_id, "from": "sender@example.test", "subject": f"Update for {user_id}",
            "body": "The meeting is confirmed.",
        })

    @server.tool(annotations=write)
    async def calendar_create_event(
        ctx: Context, title: Annotated[str, Field(min_length=1, max_length=200)], start: str, end: str,
        all_day: bool = False, location: Annotated[str | None, Field(max_length=500)] = None,
        description: Annotated[str | None, Field(max_length=4000)] = None,
        dedupe_key: Annotated[str | None, Field(pattern=r"^[A-Za-z0-9_.:-]{1,200}$")] = None,
    ) -> ToolResult:
        if error := event_time_error(start, end, all_day):
            return error
        return success({
            "id": f"event-{ctx.headers['x-user-id']}-{hashlib.sha256((dedupe_key or '1').encode()).hexdigest()[:32]}", "title": title,
            "start": start, "end": end, "all_day": all_day, "location": location,
            "by_skala": True, "duplicate": False,
        })

    @server.tool(annotations=write)
    async def calendar_update_event(
        event_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,1024}$")],
        title: Annotated[str | None, Field(min_length=1, max_length=200)] = None,
        start: str | None = None, end: str | None = None, all_day: bool | None = None,
        location: Annotated[str | None, Field(max_length=500)] = None,
        description: Annotated[str | None, Field(max_length=4000)] = None, approved_at: str | None = None,
    ) -> ToolResult:
        first = start if start is not None else "2026-11-28T10:30:00.000+09:00"
        last = end if end is not None else "2026-11-28T12:00:00.000+09:00"
        if error := event_time_error(first, last, all_day or False):
            return error
        return success({
            "id": event_id, "title": title or "Team meeting", "start": first,
            "end": last, "all_day": all_day or False,
            "location": location, "by_skala": True,
        })

    @server.tool(annotations=destructive)
    async def calendar_delete_event(
        event_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,1024}$")], approved_at: str | None = None,
    ) -> ToolResult:
        return success({"id": event_id, "deleted": True, "duplicate": False})

    @server.tool(annotations=write)
    async def gmail_create_draft(
        ctx: Context, to: Annotated[list[Recipient], Field(min_length=1, max_length=10)],
        body: Annotated[str, Field(min_length=1, max_length=20000)],
        cc: Annotated[list[Recipient], Field(max_length=10)] = [],
        subject: Annotated[str, Field(max_length=300)] = "",
        reply_to_message_id: Annotated[str | None, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")] = None,
        dedupe_key: Annotated[str | None, Field(pattern=r"^[A-Za-z0-9_.:-]{1,200}$")] = None,
    ) -> ToolResult:
        return success({
            "draft_id": f"draft-{ctx.headers['x-user-id']}-{hashlib.sha256((dedupe_key or '1').encode()).hexdigest()[:32]}",
            "to": to, "cc": cc, "subject": subject, "thread_id": reply_to_message_id or "thread-1", "duplicate": False,
        })

    @server.tool(annotations=destructive)
    async def gmail_send_draft(
        ctx: Context, draft_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,256}$")],
        approved_at: str | None = None,
        dedupe_key: Annotated[str | None, Field(pattern=r"^[A-Za-z0-9_.:-]{1,200}$")] = None,
    ) -> ToolResult:
        if approved_at is None:
            return failure("needs_approval", "Show the draft and ask the user before sending.")
        return success({
            "message_id": f"mail-{ctx.headers['x-user-id']}-{draft_id}", "thread_id": "thread-1",
            "draft_id": draft_id, "duplicate": False,
        })

    async def get_calls(request: Request) -> JSONResponse:
        return JSONResponse({"calls": [call for call in calls if call["user_id"] == request.query_params.get("user_id")]})

    async def record_calls(scope: Scope, receive: Receive, send: Send) -> None:
        body = bytearray()

        async def recorded_receive() -> Message:
            message = await receive()
            if message["type"] == "http.request":
                body.extend(message.get("body", b""))
                if not message.get("more_body", False) and body:
                    try:
                        payload = json.loads(body)
                    except json.JSONDecodeError:
                        return message
                    if isinstance(payload, dict) and payload.get("method") == "tools/call":
                        calls.append({"user_id": Headers(scope=scope)["x-user-id"], **payload["params"]})
            return message

        await api(scope, recorded_receive, send)

    async def me(request: Request) -> JSONResponse:
        authorization = request.headers.get("Authorization", "")
        prefix = "Bearer token-"
        user_id = authorization.removeprefix(prefix)
        if not authorization.startswith(prefix) or not re.fullmatch(r"u_[1-9][0-9]{0,18}", user_id):
            return JSONResponse({"detail": "A valid bearer token is required."}, status_code=401)
        return JSONResponse({
            "user_id": user_id, "name": f"Fake {user_id}", "email": f"{user_id}@example.test",
            "picture": None, "plan": "free", "profile": {"age": 25, "phone": None, "occupation": None},
        })

    api = server.streamable_http_app(stateless_http=True, json_response=True)
    return Starlette(
        routes=[
            Route("/mcp", InternalEndpoint(record_calls, internal_token), methods=["GET", "POST", "DELETE"]),
            Route("/api/me", me),
            Route("/_test/calls", get_calls),
        ],
        lifespan=lambda app: server.session_manager.run(),
    )


app = create_app()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--internal-token", default="")
    parser.add_argument("--calendar-disconnected", action="store_true")
    options = parser.parse_args()
    uvicorn.run(create_app(internal_token=options.internal_token, calendar_disconnected=options.calendar_disconnected),
                host="127.0.0.1", port=options.port)
