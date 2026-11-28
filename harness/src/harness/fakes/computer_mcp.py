"""Fake computer relay: the four computer tools at `/computer/mcp`, one fixed 1x1 workspace.

Mirrors origin/taeyun/workspaces `computer/app/mcp_tools.py`: names, arguments, `code: message`
errors (`missing_user`, `bad_argument`, `not_connected`, `unsupported`), JSON text plus
structured result, and a PNG image block before it for the screen tools. `local` (the user's
Mac) is never connected here; `not_connected=True` disconnects the workspace too. `shell`
replaces the canned command runner: `async (user_id, args) -> stdout`. Every call is
appended to `app.state.calls` as `{"user_id", "tool", "args"}`.
"""

import argparse
import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.types import CallToolResult, ImageContent, TextContent
from pydantic import Field, JsonValue
from starlette.applications import Starlette

from harness.fakes.mcp_results import failure

PNG_1X1 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
WIDTH, HEIGHT = 1, 1
POINTER_ACTIONS = ("left_click", "right_click", "double_click", "mouse_move", "left_click_drag", "scroll")
TARGETS = ("local", "workspace")
TARGET = "String. local (the user's Mac, only when the user refers to it) or workspace."

Result = Annotated[CallToolResult, dict[str, JsonValue]]
Shell = Callable[[str, dict], Awaitable[str]]


class CallError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def success(data: dict, image: bool = False) -> CallToolResult:
    content: list = [TextContent(type="text", text=json.dumps(data))]
    if image:
        content.insert(0, ImageContent(type="image", data=PNG_1X1, mime_type="image/png"))
    return CallToolResult(content=content, structured_content=data)


def check_target(value: Any) -> str:
    if value not in TARGETS:
        raise CallError("bad_argument", "target must be local or workspace.")
    return value


def check_shell(target: str, command: Any, timeout_s: Any) -> dict:
    limit = 2000 if target == "local" else 10_000
    if not isinstance(command, str) or not command.strip() or len(command) > limit:
        raise CallError("bad_argument", f"command must be a non-blank command of at most {limit} characters.")
    timeout_s = 60 if timeout_s is None else timeout_s
    if type(timeout_s) is not int or not 1 <= timeout_s <= 600:
        raise CallError("bad_argument", "timeout_s must be an integer from 1 to 600.")
    return {"command": command, "timeout_s": timeout_s}


def coordinate(value: Any, name: str) -> list[int]:
    if not isinstance(value, list) or len(value) != 2 or any(type(axis) is not int for axis in value):
        raise CallError("bad_argument", f"{name} must be two integers.")
    if not (0 <= value[0] < WIDTH and 0 <= value[1] < HEIGHT):
        raise CallError("bad_argument", f"{name} is outside the screen.")
    return value


def check_input(args: dict) -> dict:
    action = args["action"]
    if action not in (*POINTER_ACTIONS, "type", "key"):
        raise CallError("bad_argument", "action must be a supported mouse or keyboard action.")
    checked: dict = {"action": action}
    if action in POINTER_ACTIONS:
        checked["coordinate"] = coordinate(args["coordinate"], "coordinate")
    if action == "left_click_drag":
        checked["start_coordinate"] = coordinate(args["start_coordinate"], "start_coordinate")
    if action in ("type", "key"):
        text, limit = args["text"], 2000 if action == "type" else 100
        if not isinstance(text, str) or not 1 <= len(text) <= limit:
            raise CallError("bad_argument", f"text must have 1 to {limit} characters.")
        if action == "type" and "{{vault:" in text:
            raise CallError("unsupported", "Vault placeholders cannot be typed as plain text.")
        checked["text"] = text
    if action == "scroll":
        if args["scroll_direction"] not in ("up", "down", "left", "right"):
            raise CallError("bad_argument", "scroll_direction must be up, down, left or right.")
        amount = 3 if args["scroll_amount"] is None else args["scroll_amount"]
        if type(amount) is not int or not 1 <= amount <= 20:
            raise CallError("bad_argument", "scroll_amount must be an integer from 1 to 20.")
        checked.update(scroll_direction=args["scroll_direction"], scroll_amount=amount)
    return checked


async def canned_shell(user_id: str, args: dict) -> str:
    return f"ran: {args['command']}\n"


def create_app(*, not_connected: bool = False, shell: Shell = canned_shell) -> Starlette:
    server = MCPServer("fake-computer")
    calls: list[dict] = []

    def begin(ctx: Context, tool: str, args: dict) -> str:
        user_id = (ctx.headers or {}).get("x-user-id", "")
        calls.append({"user_id": user_id, "tool": tool, "args": args})
        if not user_id.strip():
            raise CallError("missing_user", "Send the user id in the X-User-Id header.")
        return user_id

    def connected(target: str) -> bool:
        return target == "workspace" and not not_connected

    def require(target: str) -> None:
        if not connected(target):
            raise CallError("not_connected", "No executor is connected for the selected computer.")

    def screen(target: str) -> dict:
        on = connected(target)
        return {"connected": on, "width": WIDTH if on else None, "height": HEIGHT if on else None}

    @server.tool(description="Check whether the Mac and the workspace are connected and their screen size.")
    async def computer_status(ctx: Context) -> Result:
        try:
            begin(ctx, "computer_status", {})
            return success({target: screen(target) for target in TARGETS})
        except CallError as error:
            return failure(error.code, error.message)

    @server.tool(description="Run one shell command on the selected computer; every call starts a new shell.")
    async def computer_shell(
        ctx: Context,
        target: Annotated[Any, Field(description=TARGET)] = None,
        command: Annotated[Any, Field(description="String. The command to run.")] = None,
        timeout_s: Annotated[Any, Field(description="Integer 1-600, default 60.")] = None,
    ) -> Result:
        try:
            user_id = begin(ctx, "computer_shell", {"target": target, "command": command, "timeout_s": timeout_s})
            args = check_shell(check_target(target), command, timeout_s)
            require(target)
            stdout = await shell(user_id, args)
            return success({
                "exit_code": 0, "stdout": stdout, "stderr": "", "timed_out": False, "truncated": False, "duration_ms": 1,
            })
        except CallError as error:
            return failure(error.code, error.message)

    @server.tool(description="Take a PNG screenshot of the selected computer.")
    async def computer_screenshot(ctx: Context, target: Annotated[Any, Field(description=TARGET)] = None) -> Result:
        try:
            begin(ctx, "computer_screenshot", {"target": target})
            require(check_target(target))
            return success({"width": WIDTH, "height": HEIGHT}, image=True)
        except CallError as error:
            return failure(error.code, error.message)

    @server.tool(description="Perform one mouse or keyboard action and return the screen afterwards.")
    async def computer_input(
        ctx: Context,
        target: Annotated[Any, Field(description=TARGET)] = None,
        action: Annotated[Any, Field(description="String. left_click, right_click, double_click, mouse_move, left_click_drag, type, key or scroll.")] = None,
        coordinate: Annotated[Any, Field(description="Two integers. Pixel position on the latest screenshot.")] = None,
        start_coordinate: Annotated[Any, Field(description="Two integers. Drag start.")] = None,
        text: Annotated[Any, Field(description="String. Text for type, key combination for key.")] = None,
        scroll_direction: Annotated[Any, Field(description="String. up, down, left or right.")] = None,
        scroll_amount: Annotated[Any, Field(description="Integer 1-20, default 3.")] = None,
    ) -> Result:
        args = {
            "action": action, "coordinate": coordinate, "start_coordinate": start_coordinate, "text": text,
            "scroll_direction": scroll_direction, "scroll_amount": scroll_amount,
        }
        try:
            begin(ctx, "computer_input", {"target": target, **args})
            check_target(target)
            check_input(args)
            require(target)
            return success({"width": WIDTH, "height": HEIGHT}, image=True)
        except CallError as error:
            return failure(error.code, error.message)

    app = server.streamable_http_app(streamable_http_path="/computer/mcp", stateless_http=True, json_response=True)
    app.state.calls = calls
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--not-connected", action="store_true")
    parser.add_argument("--shell-delay-s", type=float, default=0.0, help="QA: computer_shell answers after this many seconds")
    options = parser.parse_args()

    async def delayed_shell(user_id: str, args: dict) -> str:
        await asyncio.sleep(options.shell_delay_s)
        return await canned_shell(user_id, args)
    shell = delayed_shell if options.shell_delay_s > 0 else canned_shell
    uvicorn.run(create_app(not_connected=options.not_connected, shell=shell), host="127.0.0.1", port=options.port)
