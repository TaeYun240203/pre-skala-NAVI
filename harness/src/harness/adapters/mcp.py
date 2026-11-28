"""Per-user Streamable HTTP clients for partner MCP servers; calls never raise."""

import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field

import anyio
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, ImageContent, TextContent, Tool

logger = logging.getLogger(__name__)
SDK_WAIT_MARGIN_S = 5.0


@dataclass(frozen=True, slots=True)
class ToolResult:
    """Model-facing tool outcome; `dataclasses.asdict` gives journal-ready JSON."""

    is_error: bool = False
    data: dict | list | None = None
    text: str = ""
    images: list[dict] = field(default_factory=list)  # [{"data": base64, "mime_type": str}]


def internal_error(reason: str) -> ToolResult:
    return ToolResult(is_error=True, text=f"internal: {reason}")


class McpUnavailable(RuntimeError):
    """The server could not be reached or refused the session."""


def to_tool_result(result: CallToolResult) -> ToolResult:
    texts = [block.text for block in result.content if isinstance(block, TextContent)]
    images = [
        {"data": block.data, "mime_type": block.mime_type}
        for block in result.content if isinstance(block, ImageContent)
    ]
    return ToolResult(
        is_error=bool(result.is_error), data=result.structured_content,
        text="\n".join(texts), images=images,
    )


class GuardedTransport(httpx2.AsyncBaseTransport):
    """Turn transport failures into a 502 so the SDK fails one request, not the whole session.

    The SDK runs each POST in the session's task group without catching httpx errors; an
    escaping ReadError/ConnectError would cancel the turn. Bodies are buffered here so a
    connection dropped mid-body is caught too.
    """

    def __init__(self, session: "McpSession") -> None:
        self.session = session
        self.inner = httpx2.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        try:
            response = await self.inner.handle_async_request(request)
        except httpx2.TransportError as error:
            return self.failed(request, error)
        if request.method != "POST":
            return response
        try:
            content = await response.aread()
        except httpx2.TransportError as error:
            return self.failed(request, error)
        finally:
            with anyio.CancelScope(shield=True):
                await response.aclose()
        return httpx2.Response(
            response.status_code, headers=response.headers, content=content,
            request=request, extensions=response.extensions,
        )

    def failed(self, request: httpx2.Request, error: httpx2.TransportError) -> httpx2.Response:
        self.session.transport_error = f"{type(error).__name__}: {error}"
        return httpx2.Response(502, request=request, json={"detail": "transport failure"})

    async def aclose(self) -> None:
        await self.inner.aclose()


@dataclass(frozen=True, slots=True)
class McpServer:
    """One remote MCP endpoint; `timeout_s` bounds connecting, listing and each tool call."""

    name: str
    url: str
    timeout_s: float = 30.0
    extra_headers: Mapping[str, str] = field(default_factory=dict)

    @asynccontextmanager
    async def session(self, user_id: str) -> AsyncIterator["McpSession"]:
        """Open one client for this user; a failed connect yields a session whose calls fail."""
        session = McpSession(self)
        async with AsyncExitStack() as stack:
            try:
                # No cancel scope here: the client's task groups outlive this block.
                # HTTP reads are unbounded: only per-call limits may end a waiting call.
                http = await stack.enter_async_context(httpx2.AsyncClient(
                    headers={**self.extra_headers, "X-User-Id": user_id},
                    timeout=httpx2.Timeout(self.timeout_s, read=None), trust_env=False,
                    event_hooks={"response": [session.record_status]},
                    transport=GuardedTransport(session),
                ))
                session.client = await stack.enter_async_context(Client(
                    streamable_http_client(self.url, http_client=http),
                    read_timeout_seconds=self.timeout_s,
                ))
            except Exception as error:
                session.failure = session.reason(error)
                logger.warning("MCP server %s unavailable: %s", self.name, session.failure)
            try:
                yield session
            finally:
                session.closed = True
            try:
                await stack.aclose()
            except Exception as error:
                logger.warning("MCP server %s close failed: %s", self.name, session.reason(error))


def backend_server(url: str, internal_token: str | None, *, timeout_s: float = 30.0) -> McpServer:
    """The account module's MCP; it requires `X-Internal-Token` on every request."""
    headers = {"X-Internal-Token": internal_token} if internal_token else {}
    return McpServer("backend", url, timeout_s=timeout_s, extra_headers=headers)


class McpSession:
    """A connected (or failed) client for one user and server within one turn."""

    def __init__(self, server: McpServer) -> None:
        self.server = server
        self.client: Client | None = None
        self.failure: str | None = None
        self.closed = False
        self.http_status: int | None = None
        self.transport_error: str | None = None

    async def record_status(self, response: httpx2.Response) -> None:
        if response.status_code >= 400:
            self.http_status = response.status_code

    def reason(self, error: BaseException) -> str:
        if self.transport_error is not None:
            return f"{self.server.name} unreachable ({self.transport_error})"
        if self.http_status is not None:
            return f"{self.server.name} answered HTTP {self.http_status}"
        while isinstance(error, BaseExceptionGroup) and len(error.exceptions) == 1:
            error = error.exceptions[0]
        if isinstance(error, TimeoutError):
            return f"{self.server.name} timed out after {self.server.timeout_s:g}s"
        return f"{self.server.name} unreachable ({type(error).__name__}: {error})"

    async def list_tools(self) -> list[Tool]:
        """All tools the server reports for this user; raises McpUnavailable on failure."""
        if self.client is None:
            raise McpUnavailable(self.failure or f"{self.server.name} session is closed")
        tools: list[Tool] = []
        cursor: str | None = None
        self.http_status = None
        self.transport_error = None
        try:
            with anyio.fail_after(self.server.timeout_s):
                while True:
                    page = await self.client.list_tools(cursor=cursor)
                    tools.extend(page.tools)
                    if not (cursor := page.next_cursor):
                        return tools
        except Exception as error:
            raise McpUnavailable(self.reason(error)) from error

    async def call_tool(self, name: str, args: dict, *, timeout_s: float | None = None) -> ToolResult:
        """Server tool errors come back as-is; transport, HTTP and timeout failures as `internal:`."""
        if self.client is None or self.closed:
            return internal_error(self.failure or f"{self.server.name} session is closed")
        limit = self.server.timeout_s if timeout_s is None else timeout_s
        self.http_status = None
        self.transport_error = None
        try:
            with anyio.fail_after(limit):
                # The SDK's own wait sits above `limit` so the call limit always decides.
                result = await self.client.call_tool(name, args, read_timeout_seconds=limit + SDK_WAIT_MARGIN_S)
        except TimeoutError:
            logger.warning("MCP call %s.%s timed out after %gs", self.server.name, name, limit)
            return internal_error(f"{self.server.name} timed out after {limit:g}s")
        except Exception as error:
            reason = self.reason(error)
            logger.warning("MCP call %s.%s failed: %s", self.server.name, name, reason)
            return internal_error(reason)
        return to_tool_result(result)
