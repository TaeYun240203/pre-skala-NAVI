"""Fixed backend fixtures with per-request user identity."""

import argparse
import json
from typing import assert_never

import uvicorn
from mcp import MCPError
from mcp.server import Server, ServerRequestContext
from mcp.types import (
    INVALID_PARAMS, CallToolRequestParams, CallToolResult, ListToolsResult,
    PaginatedRequestParams, Tool,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from harness.fakes.mcp_results import failure, success


class CalendarArgs(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    days_ahead: int = Field(default=1, ge=0, le=14)
    days_back: int = Field(default=0, ge=0, le=7)
    limit: int = Field(default=10, ge=1)


class SearchArgs(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    query: str = "is:unread in:inbox"
    limit: int = Field(default=5, ge=1)


class ReadArgs(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    message_id: str


class ProfileArgs(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")


def create_app(*, calendar_disconnected: bool = False) -> Starlette:
    """Create a fake account API and four read-only MCP tools."""
    models: dict[str, type[CalendarArgs] | type[SearchArgs] | type[ReadArgs] | type[ProfileArgs]] = {
        "calendar_list_events": CalendarArgs, "gmail_search": SearchArgs,
        "gmail_read": ReadArgs, "profile_get": ProfileArgs,
    }

    async def list_tools(ctx: ServerRequestContext, params: PaginatedRequestParams | None) -> ListToolsResult:
        return ListToolsResult(tools=[
            Tool(name=name, description=f"Fake {name}.", input_schema=model.model_json_schema())
            for name, model in models.items()
        ])

    async def call_tool(ctx: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
        if params.name not in models:
            raise MCPError(INVALID_PARAMS, f"Unknown tool: {params.name}")
        user_id = ctx.request.headers.get("X-User-Id", "").strip() if ctx.request else ""
        if not user_id:
            return failure("missing_user", "X-User-Id is required.")
        try:
            args = models[params.name].model_validate_json(json.dumps(params.arguments or {}))
        except ValidationError as error:
            return failure("bad_argument", error.errors()[0]["msg"])
        mail_id = f"mail-{user_id}-1"
        mail = {
            "id": mail_id, "from": "sender@example.test", "subject": f"Update for {user_id}",
            "date": "2026-11-28T09:00:00.000+09:00", "snippet": "The meeting is confirmed.", "unread": True,
        }
        match args:
            case CalendarArgs():
                if calendar_disconnected:
                    return failure("not_connected", "Google calendar is not connected.")
                return success({"now": "2026-11-28T09:10:00.000+09:00", "events": [{
                    "id": f"event-{user_id}-1", "title": "Team meeting",
                    "start": "2026-11-28T10:30:00.000+09:00", "end": "2026-11-28T12:00:00.000+09:00",
                    "all_day": False, "location": "Room 301",
                }]})
            case SearchArgs():
                return success({"messages": [mail]})
            case ReadArgs():
                if args.message_id != mail_id:
                    return failure("not_found", "Message not found for this user.")
                return success({**mail, "body": "The meeting is confirmed."})
            case ProfileArgs():
                return success({"name": f"Fake {user_id}", "age": 25, "phone": None, "income": None})
            case unreachable:
                assert_never(unreachable)

    async def me(request: Request) -> JSONResponse:
        authorization = request.headers.get("Authorization", "")
        prefix = "Bearer token-"
        user_id = authorization.removeprefix(prefix)
        if not authorization.startswith(prefix) or not user_id or any(char.isspace() for char in user_id):
            return JSONResponse({"detail": "A valid bearer token is required."}, status_code=401)
        return JSONResponse({
            "user_id": user_id, "name": f"Fake {user_id}", "email": f"{user_id}@example.test",
            "picture": None, "plan": "free", "profile": {"age": 25, "phone": None, "income": None},
        })

    server = Server("fake-backend", on_list_tools=list_tools, on_call_tool=call_tool)
    return server.streamable_http_app(
        stateless_http=True, json_response=True, custom_starlette_routes=[Route("/api/me", me)],
    )


app = create_app()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--calendar-disconnected", action="store_true")
    options = parser.parse_args()
    uvicorn.run(create_app(calendar_disconnected=options.calendar_disconnected), host="127.0.0.1", port=options.port)
