import asyncio
import os
import sys
from contextlib import suppress
from dataclasses import dataclass
from itertools import count

import wire


@dataclass
class _Approval:
    deadline: float
    answer: asyncio.Future


class Channel:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.closed = asyncio.Event()
        self._connected = None
        self._ids = count(1)
        self._pending = {}
        self._task = None
        self._transport = None

    def start(self):
        self._task = asyncio.create_task(self._read())

    def _mark_closed(self):
        self.closed.set()
        for pending in self._pending.values():
            if not pending.answer.done():
                pending.answer.set_result("cancelled")

    def _write(self, message):
        if self.closed.is_set():
            return False
        try:
            self.writer.write(wire.encode_line(message))
            self.writer.flush()
        except OSError:
            if self.writer is getattr(sys.stdout, "buffer", None):
                with open(os.devnull, "wb") as sink:
                    os.dup2(sink.fileno(), self.writer.fileno())
            self._mark_closed()
            return False
        return True

    def _cancel(self, id, why):
        pending = self._pending.pop(id, None)
        if pending is not None and not pending.answer.done():
            sent = self._write(wire.approve_cancel(id))
            if sent:
                print(f"[approve] cancel id={id} why={why}", file=sys.stderr)
            pending.answer.set_result("timeout" if sent and why == "timeout" else "cancelled")

    async def ask(self, kind, summary, for_id, timeout_s=120):
        id = f"a{next(self._ids)}"
        if not self._write(wire.approve_request(id, kind, summary)):
            return "cancelled"
        loop = asyncio.get_running_loop()
        pending = _Approval(loop.time() + timeout_s, loop.create_future())
        self._pending[id] = pending
        print(f"[approve] request id={id} for={for_id}", file=sys.stderr)
        try:
            async with asyncio.timeout_at(pending.deadline):
                answer = await asyncio.shield(pending.answer)
                return "cancelled" if self.closed.is_set() else answer
        except TimeoutError:
            if self.closed.is_set():
                return "cancelled"
            if pending.answer.done():
                return pending.answer.result()
            self._cancel(id, "timeout")
            return pending.answer.result()
        except asyncio.CancelledError:
            self._cancel(id, "cancel")
            raise
        finally:
            self._pending.pop(id, None)

    def cancel_all(self, why="lost"):
        for id in tuple(self._pending):
            self._cancel(id, why)

    def set_connected(self, connected):
        if self._connected != connected:
            self._connected = connected
            self._write(wire.state(connected))

    async def _read(self):
        def dropped(length):
            print(f"[approve] dropped bytes={length}", file=sys.stderr)

        lines = wire.LineReader(dropped)
        loop = asyncio.get_running_loop()
        try:
            while not self.closed.is_set() and (chunk := await self.reader.read(4_096)):
                for line in lines.feed(chunk):
                    reply = wire.parse_desktop(line)
                    if reply is None:
                        dropped(len(line))
                        continue
                    id = reply["id"]
                    pending = self._pending.get(id)
                    if pending is not None and not pending.answer.done() and loop.time() < pending.deadline:
                        allow = reply["allow"]
                        print(f"[approve] reply id={id} allow={str(allow).lower()}", file=sys.stderr)
                        pending.answer.set_result("allow" if allow else "deny")
        except OSError:
            pass
        finally:
            self._mark_closed()

    async def close(self):
        if self._transport is not None:
            self._transport.close()
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
        self._mark_closed()


async def open_stdio():
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    transport, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer)
    channel = Channel(reader, sys.stdout.buffer)
    channel._transport = transport
    return channel
