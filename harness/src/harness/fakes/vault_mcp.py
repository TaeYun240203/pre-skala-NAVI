"""Fake personal-data vault: `vault_sites` and `browse` at `/vault/mcp`.

Mirrors origin/taeyun/vault `vault/app/mcp_tools.py`: results are one JSON or plain text
block without values, errors are `code: message` (`missing_user`, `bad_argument`,
`not_connected`). Each user has one login entry whose label names the user. `browse_task`
replaces the canned browser agent: `async (user_id, task, site) -> result text`. Every call
is appended to `app.state.calls` as `{"user_id", "tool", "args"}`.
"""

import argparse
import json
from collections.abc import Awaitable, Callable
from typing import Annotated

import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.types import CallToolResult, TextContent
from pydantic import Field
from starlette.applications import Starlette

from harness.fakes.mcp_results import failure

SITE = "https://portal.example.test"
Browse = Callable[[str, str, str], Awaitable[str]]


async def canned_browse(user_id: str, task: str, site: str) -> str:
    return f"Done at {site}: {task}"


def text_result(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)])


def create_app(*, not_connected: bool = False, browse_task: Browse = canned_browse) -> Starlette:
    server = MCPServer("fake-vault")
    calls: list[dict] = []

    def begin(ctx: Context, tool: str, args: dict) -> str:
        user_id = (ctx.headers or {}).get("x-user-id", "")
        calls.append({"user_id": user_id, "tool": tool, "args": args})
        return user_id

    @server.tool(description=(
        "List the sites and placeholders stored in the user's vault; the list holds no values. "
        "Use browse for sites that need a login. Never put placeholders into shell commands or computer_input."
    ))
    async def vault_sites(ctx: Context) -> CallToolResult:
        user_id = begin(ctx, "vault_sites", {})
        if not user_id.strip():
            return failure("missing_user", "X-User-Id is required.")
        entry = "v_1"
        return text_result(json.dumps({"items": [{
            "id": entry, "label": f"Portal of {user_id}", "kind": "login", "site": SITE,
            "placeholders": {field: f"{{{{vault:{entry}.{field}}}}}" for field in ("username", "password")},
        }]}, ensure_ascii=False))

    @server.tool(description="Hand a website task that needs a login or payment to the workspace browser; it can take ten minutes.")
    async def browse(
        ctx: Context,
        task: Annotated[str | None, Field(description="The task for the browser.")] = None,
        site: Annotated[str | None, Field(description="The site address; HTTPS when the scheme is omitted.")] = None,
    ) -> CallToolResult:
        user_id = begin(ctx, "browse", {"task": task, "site": site})
        if not user_id.strip():
            return failure("missing_user", "X-User-Id is required.")
        if task is None or not task.strip() or site is None or not site.strip():
            return failure("bad_argument", "Give both task and site.")
        if not_connected:
            return failure("not_connected", "The user's workspace is not connected.")
        return text_result(await browse_task(user_id, task, site))

    app = server.streamable_http_app(streamable_http_path="/vault/mcp", stateless_http=True, json_response=True)
    app.state.calls = calls
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--not-connected", action="store_true")
    options = parser.parse_args()
    uvicorn.run(create_app(not_connected=options.not_connected), host="127.0.0.1", port=options.port)
