"""Bounded, event-driven live ASGI servers for integration tests."""

import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio
import uvicorn
from starlette.types import ASGIApp


class LiveServer(uvicorn.Server):
    """Signal actual socket readiness and stop without a polling test loop."""

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(uvicorn.Config(
            app, host="127.0.0.1", port=0, log_level="error", lifespan="on",
            timeout_graceful_shutdown=2, ws="none",
        ))
        self.ready = anyio.Event()
        self.stopping = anyio.Event()
        self.finished = anyio.Event()

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets)
        self.ready.set()

    async def main_loop(self) -> None:
        await self.stopping.wait()

    async def run_socket(self, sock: socket.socket) -> None:
        try:
            await self.serve(sockets=[sock])
        finally:
            self.finished.set()


@asynccontextmanager
async def serve_app(app: ASGIApp, port: int = 0) -> AsyncIterator[str]:
    """Yield a ready loopback URL; own and close both server task and socket."""
    server = LiveServer(app)
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        address = f"http://127.0.0.1:{sock.getsockname()[1]}"
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(server.run_socket, sock)
            try:
                with anyio.fail_after(5):
                    await server.ready.wait()
                yield address
            finally:
                server.stopping.set()
                with anyio.fail_after(5, shield=True):
                    await server.finished.wait()
