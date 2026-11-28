import asyncio
import os
import sys
from contextlib import suppress
from urllib.parse import urlencode

import wire
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

VNC_HOST = "127.0.0.1"
VNC_PORT = 5900
_streams = set()
_stopping = False


def _open_vnc():
    if socket_path := os.environ.get("VNC_SOCKET"):
        return asyncio.open_unix_connection(socket_path)
    return asyncio.open_connection(VNC_HOST, int(os.environ.get("VNC_PORT", VNC_PORT)))


async def _forward(ws, reader, writer):
    async def from_vnc():
        while chunk := await reader.read(65_536):
            await ws.send(chunk)

    async def to_vnc():
        async for frame in ws:
            if isinstance(frame, bytes):
                writer.write(frame)
                await writer.drain()

    tasks = {asyncio.create_task(from_vnc()), asyncio.create_task(to_vnc())}
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def open_stream(server_url, token, id, *, terminal=False):
    if _stopping:
        return
    task = asyncio.current_task()
    _streams.add(task)
    cause = "connect"
    try:
        query = urlencode({"id": id})
        url = wire.ws_url(server_url, "/computer/v1/stream?" + query)
        async with connect(url, additional_headers={"Authorization": f"Bearer {token}"}) as ws:
            if terminal:
                from terminal import serve_pty
                cause = "pty"
                await serve_pty(ws)
                return
            cause = "vnc"
            reader, writer = await asyncio.wait_for(_open_vnc(), 10)
            cause = "closed"
            print(f"[stream] open id={id}", file=sys.stderr)
            try:
                await _forward(ws, reader, writer)
            finally:
                writer.close()
                with suppress(OSError):
                    await writer.wait_closed()
                await ws.close(code=1000)
                print(f"[stream] closed id={id}", file=sys.stderr)
    except (ConnectionClosed, InvalidHandshake, OSError, TimeoutError):
        print(f"[stream] failed id={id} cause={cause}", file=sys.stderr)
    finally:
        _streams.discard(task)


async def close_all():
    global _stopping
    _stopping = True
    tasks = tuple(_streams)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
