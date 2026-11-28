import asyncio
import os
import tempfile
from urllib.parse import parse_qs, urlsplit

import bridge
import pytest
from websockets.asyncio.server import serve

pytestmark = pytest.mark.anyio


async def test_x1_binary_roundtrip_and_encoded_id(monkeypatch):
    greeting = b"RFB 003.008\n"
    client_frame = b"\xff\x00RFB"
    stream_id = "st_3 /+한글?"
    seen = asyncio.Queue()

    async def vnc(reader, writer):
        try:
            writer.write(greeting)
            await writer.drain()
            await seen.put(await reader.readexactly(len(client_frame)))
        finally:
            writer.close()
            await writer.wait_closed()

    async def relay(ws):
        url = urlsplit(ws.request.path)
        await seen.put((url.path, parse_qs(url.query), ws.request.headers["Authorization"]))
        await seen.put(await ws.recv())
        await ws.send("버릴 프레임")
        await ws.send(client_frame)
        await ws.wait_closed()

    async with (
        await asyncio.start_server(vnc, "127.0.0.1", 0) as vnc_server,
        serve(relay, "127.0.0.1", 0) as relay_server,
    ):
        monkeypatch.setattr(bridge, "VNC_PORT", vnc_server.sockets[0].getsockname()[1])
        url = f"http://127.0.0.1:{relay_server.sockets[0].getsockname()[1]}"
        await asyncio.wait_for(bridge.open_stream(url, "fake", stream_id), 3)
        assert seen.get_nowait() == ("/computer/v1/stream", {"id": [stream_id]}, "Bearer fake")
        assert seen.get_nowait() == greeting
        assert seen.get_nowait() == client_frame
        assert not bridge._streams


async def test_x2_vnc_eof_closes_websocket_normally(monkeypatch):
    closed = asyncio.Queue()

    async def vnc(_, writer):
        writer.close()
        await writer.wait_closed()

    async def relay(ws):
        await ws.wait_closed()
        await closed.put(ws.close_code)

    async with (
        await asyncio.start_server(vnc, "127.0.0.1", 0) as vnc_server,
        serve(relay, "127.0.0.1", 0) as relay_server,
    ):
        monkeypatch.setattr(bridge, "VNC_PORT", vnc_server.sockets[0].getsockname()[1])
        url = f"http://127.0.0.1:{relay_server.sockets[0].getsockname()[1]}"
        await asyncio.wait_for(bridge.open_stream(url, "fake", "st_9"), 3)
        assert await asyncio.wait_for(closed.get(), 3) == 1000


async def _echo(reader, writer):
    try:
        while chunk := await reader.read(65_536):
            writer.write(chunk)
            await writer.drain()
    finally:
        writer.close()
        await writer.wait_closed()


async def _roundtrip(frame):
    echoed = asyncio.Queue()

    async def relay(ws):
        await ws.send(frame)
        await echoed.put(await ws.recv())
        await ws.close()

    async with serve(relay, "127.0.0.1", 0) as relay_server:
        url = f"http://127.0.0.1:{relay_server.sockets[0].getsockname()[1]}"
        await asyncio.wait_for(bridge.open_stream(url, "fake", "st_echo"), 3)
    return echoed.get_nowait()


async def test_vnc_socket_takes_precedence(monkeypatch):
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "vnc.sock")
        async with await asyncio.start_unix_server(_echo, path):
            monkeypatch.setenv("VNC_SOCKET", path)
            monkeypatch.setenv("VNC_PORT", "1")
            assert await _roundtrip(b"unix-frame") == b"unix-frame"


async def test_vnc_port_from_environment(monkeypatch):
    monkeypatch.delenv("VNC_SOCKET", raising=False)
    monkeypatch.setattr(bridge, "VNC_PORT", 1)
    async with await asyncio.start_server(_echo, "127.0.0.1", 0) as vnc_server:
        monkeypatch.setenv("VNC_PORT", str(vnc_server.sockets[0].getsockname()[1]))
        assert await _roundtrip(b"tcp-frame") == b"tcp-frame"
