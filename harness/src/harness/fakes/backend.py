"""Fixed backend fixtures with per-request user identity."""

import argparse
import hmac
import re
from typing import Annotated

import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field, JsonValue
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from harness.fakes.mcp_results import failure, success


ToolResult = Annotated[CallToolResult, dict[str, JsonValue]]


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
    """Create four account-compatible tools with deterministic fixtures per user."""
    server = MCPServer("fake-backend")
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False)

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
            "all_day": False, "location": "Room 301",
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
            Route("/mcp", InternalEndpoint(api, internal_token), methods=["GET", "POST", "DELETE"]),
            Route("/api/me", me),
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
