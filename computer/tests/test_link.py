import asyncio
import json
import os
import signal
import socket
from contextlib import asynccontextmanager, suppress
from http import HTTPStatus
from pathlib import Path

import link
import pytest
import wire
from websockets.asyncio.server import serve

pytestmark = pytest.mark.anyio

HELLO = wire.hello("local", 1232, 800)
READY = json.dumps({"type": "ready", "user_id": "u_1"})


class FakeRunner:
    def __init__(self):
        self.calls = []
        self.seen = asyncio.Event()

    def submit(self, message):
        self.calls.append(("submit", message))
        self.seen.set()

    def cancel(self, id):
        self.calls.append(("cancel", id))
        self.seen.set()

    def drop_all(self):
        self.calls.append(("drop_all", None))
        self.seen.set()


class FakeChannel:
    def __init__(self):
        self.states = []
        self.connected = asyncio.Event()

    def set_connected(self, connected):
        self.states.append(connected)
        if connected:
            self.connected.set()


@asynccontextmanager
async def _linked(handler, *, process_request=None, hello=HELLO):
    async with serve(handler, "127.0.0.1", 0, process_request=process_request) as server:
        port = server.sockets[0].getsockname()[1]
        runner, channel = FakeRunner(), FakeChannel()
        client = link.Link(f"http://127.0.0.1:{port}", "fake", hello, runner, channel)
        task = asyncio.create_task(client.run())
        try:
            yield client, runner, channel, task
        finally:
            await client.close()


async def test_l1_hello_and_ready():
    saw = []

    async def handle(ws):
        saw.extend([ws.request.headers["Authorization"], json.loads(await ws.recv())])
        await ws.send(READY)
        await ws.wait_closed()

    async with _linked(handle) as (_, _, channel, _):
        await asyncio.wait_for(channel.connected.wait(), 3)
        assert saw == ["Bearer fake", HELLO]
        assert channel.states == [True]


@pytest.mark.parametrize("target", ["local", "workspace"])
async def test_l2_dispatch_only_after_ready(monkeypatch, target):
    request = {"type": "run", "id": "c_1", "tool": "screenshot", "args": {}}
    streams = []

    async def open_stream(server_url, token, id):
        streams.append((server_url, token, id))

    async def handle(ws):
        await ws.recv()
        await ws.send(json.dumps({**request, "id": "early"}))
        await ws.send(READY)
        await ws.send("not json")
        await ws.send(json.dumps(request))
        await ws.send(json.dumps({"type": "stream", "id": "st_wrong", "kind": "other"}))
        await ws.send(json.dumps({"type": "stream", "id": "st_1", "kind": "screen"}))
        await ws.send(json.dumps({"type": "cancel", "id": "c_1"}))
        await ws.send(json.dumps({"type": "run", "id": "c_2", "tool": "screenshot", "args": {}}))
        await ws.wait_closed()

    monkeypatch.setattr(link.bridge, "open_stream", open_stream)
    async with _linked(handle, hello={**HELLO, "target": target}) as (client, runner, _, _):
        async with asyncio.timeout(3):
            while len(runner.calls) < 3:
                runner.seen.clear()
                await runner.seen.wait()
        await asyncio.sleep(0)
        assert runner.calls == [("submit", request), ("cancel", "c_1"), ("submit", {**request, "id": "c_2"})]
        assert streams == ([(client.server_url, "fake", "st_1")] if target == "workspace" else [])


async def test_l3_retry_rejections(monkeypatch):
    sleeps = []
    attempts = 0
    seen = asyncio.Event()

    async def pause(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 7:
            seen.set()
            await asyncio.Future()

    async def handle(ws):
        await ws.recv()
        await ws.send(json.dumps({"type": "error", "code": "unauthorized", "message": "거절"}))
        await ws.close(code=1008)

    def request(ws, _):
        nonlocal attempts
        attempts += 1
        if attempts == 7:
            return ws.respond(HTTPStatus.FORBIDDEN, "거절")
        return None

    monkeypatch.setattr(link, "sleep", pause)
    async with _linked(handle, process_request=request) as (_, runner, channel, _):
        await asyncio.wait_for(seen.wait(), 3)
        assert sleeps == [1, 2, 4, 8, 16, 30, 30]
        assert runner.calls == [("drop_all", None)] * 7
        assert channel.states == [False] * 7


async def test_l4_ready_resets_backoff(monkeypatch):
    sleeps = []
    requests = 0
    seen = asyncio.Event()

    async def pause(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 4:
            seen.set()
            await asyncio.Future()

    async def handle(ws):
        nonlocal requests
        requests += 1
        await ws.recv()
        if requests == 3:
            await ws.send(READY)
        await ws.close()

    monkeypatch.setattr(link, "sleep", pause)
    async with _linked(handle) as (_, _, channel, _):
        await asyncio.wait_for(seen.wait(), 3)
        assert sleeps == [1, 2, 1, 2]
        assert channel.states == [False, False, True, False, False]


async def test_l5_close_is_normal_and_reports_disconnect():
    close_codes = asyncio.Queue()

    async def handle(ws):
        await ws.recv()
        await ws.send(READY)
        await ws.wait_closed()
        await close_codes.put(ws.close_code)

    async with _linked(handle) as (client, _, channel, task):
        await asyncio.wait_for(channel.connected.wait(), 3)
        await asyncio.wait_for(client.close(), 3)
        assert await asyncio.wait_for(close_codes.get(), 3) == 1000
        assert channel.states == [True, False]
        assert task.done()


@pytest.mark.parametrize("sigterm", [False, True])
async def test_l6_eof_while_reconnecting(sigterm):
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    executor = Path(__file__).resolve().parents[1] / "executor" / "executor.py"
    env = {**os.environ, "SERVER_URL": f"http://127.0.0.1:{port}", "ACCESS_TOKEN": "fake"}
    env.pop("EXECUTOR_TARGET", None)
    process = await asyncio.create_subprocess_exec(
        str(executor), env=env, process_group=0, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(20):
            assert json.loads(await process.stdout.readline()) == wire.state(False)
            while line := await process.stderr.readline():
                if b"[link] closed retry=" in line:
                    break
            else:
                pytest.fail("재연결 대기를 관측하지 못했습니다.")
        executor_pid = process.pid
        if sigterm:
            # uv 감독 프로세스가 아니라 표준 입력을 읽는 실행기에 신호를 보냅니다.
            ps = await asyncio.create_subprocess_exec("ps", "-axo", "pid=,ppid=", stdout=asyncio.subprocess.PIPE)
            processes, _ = await ps.communicate()
            children = [
                pid for pid, parent_pid in (map(int, row.split()) for row in processes.splitlines())
                if parent_pid == process.pid
            ]
            if children:
                executor_pid, = children
        async with asyncio.timeout(5):
            process.stdin.close()
            if sigterm:
                with suppress(ProcessLookupError):
                    os.kill(executor_pid, signal.SIGTERM)
            _, stderr = await process.communicate()
            assert process.returncode == 0
            assert stderr.count(b"[executor] exit") == 1
            if not sigterm:
                assert b"[executor] stdin closed" in stderr
    finally:
        if process.returncode is None:
            process.kill()
            await process.communicate()
