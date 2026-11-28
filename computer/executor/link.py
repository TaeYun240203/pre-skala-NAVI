import asyncio
import json
import sys
from asyncio import sleep
from contextlib import suppress

import bridge
import wire
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

_LINK_ERRORS = (ConnectionClosed, InvalidHandshake, OSError, TimeoutError)
_RETRIES = (1, 2, 4, 8, 16, 30)


class Link:
    def __init__(self, server_url, token, hello, runner, channel=None):
        self.server_url = server_url
        self.token = token
        self.url = wire.ws_url(server_url, "/computer/v1/connect")
        self.headers = {"Authorization": f"Bearer {token}"}
        self.hello = hello
        self.runner = runner
        self.channel = channel
        self._ws = None
        self._task = None
        self._stopping = False
        self._stream_tasks = set()

    def begin_shutdown(self):
        self._stopping = True

    async def run(self):
        self._task = asyncio.current_task()
        attempt = 0
        retry_index = 0
        while not self._stopping:
            attempt += 1
            print(f"[link] connecting attempt={attempt}", file=sys.stderr)
            ready = False
            try:
                async with connect(self.url, additional_headers=self.headers) as ws:
                    self._ws = ws
                    await ws.send(json.dumps(self.hello))
                    async for frame in ws:
                        if self._stopping:
                            break
                        message = wire.parse_server(frame)
                        if message is None:
                            continue
                        kind = message["type"]
                        if kind == "error":
                            print(f"[link] error code={message['code']}", file=sys.stderr)
                            await ws.wait_closed()
                            break
                        if not ready:
                            if kind == "ready":
                                ready = True
                                print(f"[link] ready user={message['user_id']}", file=sys.stderr)
                                if self.channel is not None:
                                    self.channel.set_connected(True)
                        elif kind == "run":
                            self.runner.submit(message)
                        elif kind == "cancel":
                            self.runner.cancel(message["id"])
                        elif kind == "stream" and self.hello["target"] == "workspace":
                            if message["kind"] == "screen":
                                job = bridge.open_stream(self.server_url, self.token, message["id"])
                            elif message["kind"] == "terminal" and self.hello.get("terminal_input") is True:
                                job = bridge.open_stream(self.server_url, self.token, message["id"], terminal=True)
                            else:
                                continue
                            task = asyncio.create_task(job)
                            self._stream_tasks.add(task)
                            task.add_done_callback(self._stream_tasks.discard)
            except _LINK_ERRORS:
                pass
            finally:
                self._ws = None
                streams = tuple(self._stream_tasks)
                for stream in streams:
                    stream.cancel()
                await asyncio.gather(*streams, return_exceptions=True)
                if not self._stopping:
                    self.runner.drop_all()
                if self.channel is not None:
                    self.channel.set_connected(False)
            if self._stopping:
                break
            if ready:
                retry_index = 0
                attempt = 0
            delay = _RETRIES[retry_index]
            retry_index = min(retry_index + 1, len(_RETRIES) - 1)
            print(f"[link] closed retry={delay}", file=sys.stderr)
            await sleep(delay)

    async def send(self, result):
        ws = self._ws
        if ws is not None and not self._stopping:
            try:
                await ws.send(json.dumps(result))
            except _LINK_ERRORS:
                await ws.close()

    async def close(self):
        self.begin_shutdown()
        if self._ws is not None:
            await self._ws.close(code=1000)
        elif self._task is not None:
            self._task.cancel()
        if self._task is not None:
            with suppress(asyncio.CancelledError):
                await self._task
