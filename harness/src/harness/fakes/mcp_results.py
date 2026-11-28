"""MCP result encoding shared by the fake partner servers."""

import json

from mcp.types import CallToolResult, TextContent
from pydantic import JsonValue


def success(data: dict[str, JsonValue]) -> CallToolResult:
    return CallToolResult(
        structured_content=data,
        content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
    )


def failure(code: str, detail: str) -> CallToolResult:
    return CallToolResult(
        is_error=True, content=[TextContent(type="text", text=f"{code}: {detail}")],
    )
