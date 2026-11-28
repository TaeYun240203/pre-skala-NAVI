"""Config-gated partner MCP servers: the computer relay and the personal-data vault.

`COMPUTER_MCP_URL` adds the relay (`computer_status`, `computer_shell`, `computer_screenshot`,
`computer_input`); its calls wait up to 745 s, above the relay's own 735 s + 1 s cancel.
`VAULT_MCP_URL` adds the vault (`vault_sites`, `browse`, profile writes); `browse` waits up to 625 s, above
the vault's 610 s, other vault tools keep the default limit. Unset URLs add nothing. Both
servers get the turn's `X-User-Id` on every request, and also `X-Internal-Token` when
`INTERNAL_TOKEN` is set; their tools are never journaled.
"""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from mcp.types import Tool

from harness.adapters.mcp import McpServer, McpSession, ToolResult
from harness.config import Settings
from harness.tools import VAULT_SERVER

COMPUTER_SERVER = "computer"
COMPUTER_CALL_TIMEOUT_S = 745.0
VAULT_BROWSE_TIMEOUT_S = 625.0


class OptionalSession:
    def __init__(self, inner: McpSession, server: "OptionalServer") -> None:
        self.inner = inner
        self.server = server

    async def list_tools(self) -> list[Tool]:
        return await self.inner.list_tools()

    async def call_tool(self, name: str, args: dict, *, timeout_s: float | None = None) -> ToolResult:
        limit = self.server.call_timeout(name) if timeout_s is None else timeout_s
        return await self.inner.call_tool(name, args, timeout_s=limit)


@dataclass(frozen=True, slots=True)
class OptionalServer(McpServer):
    """`timeout_s` bounds connecting and listing; `call_timeout_s` (None: `timeout_s`) each call,
    `tool_timeouts` overrides it per tool name."""

    call_timeout_s: float | None = None
    tool_timeouts: Mapping[str, float] = field(default_factory=dict)

    def call_timeout(self, tool: str) -> float:
        default = self.timeout_s if self.call_timeout_s is None else self.call_timeout_s
        return self.tool_timeouts.get(tool, default)

    @asynccontextmanager
    async def session(self, user_id: str) -> AsyncIterator[OptionalSession]:
        async with McpServer.session(self, user_id) as inner:
            yield OptionalSession(inner, self)


def optional_servers(settings: Settings) -> list[McpServer]:
    servers: list[McpServer] = []
    headers = {"X-Internal-Token": settings.internal_token} if settings.internal_token else {}
    if settings.computer_mcp_url:
        servers.append(OptionalServer(
            COMPUTER_SERVER, settings.computer_mcp_url, call_timeout_s=COMPUTER_CALL_TIMEOUT_S, extra_headers=headers,
        ))
    if settings.vault_mcp_url:
        servers.append(OptionalServer(
            VAULT_SERVER, settings.vault_mcp_url, tool_timeouts={"browse": VAULT_BROWSE_TIMEOUT_S}, extra_headers=headers,
        ))
    return servers
