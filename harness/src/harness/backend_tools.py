"""The account module's MCP as the harness sees it: token rejection becomes a tool result.

The account module checks `X-Internal-Token` before any MCP request, so a missing or wrong
token fails tool listing too. Its tools stay offered under their own names, and every call
answers `internal: backend rejected the internal token`, so the model can say so and the
turn still ends.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from mcp.types import Tool

from harness.adapters.mcp import McpServer, McpSession, McpUnavailable, ToolResult, internal_error

logger = logging.getLogger(__name__)

REJECTED = "backend rejected the internal token"
WRITE_TOOLS = (
    "calendar_create_event", "calendar_update_event", "calendar_delete_event",
    "gmail_create_draft", "gmail_send_draft",
)
BACKEND_TOOLS = ("profile_get", "calendar_list_events", "gmail_search", "gmail_read", *WRITE_TOOLS)


class BackendSession:
    def __init__(self, inner: McpSession) -> None:
        self.inner = inner
        self.server = inner.server
        self.rejected = False

    async def list_tools(self) -> list[Tool]:
        try:
            return await self.inner.list_tools()
        except McpUnavailable:
            if self.inner.http_status != 401:
                raise
        self.rejected = True
        logger.warning("MCP server %s: %s; its tools answer with that error", self.server.name, REJECTED)
        return [
            Tool(name=name, description=f"Unavailable: {REJECTED}.", input_schema={"type": "object", "properties": {}})
            for name in BACKEND_TOOLS
        ]

    async def call_tool(self, name: str, args: dict, *, timeout_s: float | None = None) -> ToolResult:
        if self.rejected:
            return internal_error(REJECTED)
        result = await self.inner.call_tool(name, args, timeout_s=timeout_s)
        if result.is_error and self.inner.http_status == 401:
            return internal_error(REJECTED)
        return result


@dataclass(frozen=True, slots=True)
class BackendServer(McpServer):
    @asynccontextmanager
    async def session(self, user_id: str) -> AsyncIterator[BackendSession]:
        async with McpServer.session(self, user_id) as inner:
            yield BackendSession(inner)


def backend_server(url: str, internal_token: str | None, *, timeout_s: float = 30.0) -> McpServer:
    """Drop-in for `harness.adapters.mcp.backend_server`; called once at startup, it logs a missing token."""
    if not internal_token:
        logger.warning("BACKEND_MCP_URL is set but INTERNAL_TOKEN is not; the backend will reject every call")
    headers = {"X-Internal-Token": internal_token} if internal_token else {}
    return BackendServer("backend", url, timeout_s=timeout_s, extra_headers=headers)
