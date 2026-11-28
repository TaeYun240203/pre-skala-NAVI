import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from itertools import count

import anyio
from starlette.websockets import WebSocketDisconnect

logger = logging.getLogger(__name__)
BROWSE_DEADLINE_S = 600
EXECUTOR_ERRORS = ("denied", "approval_timeout", "bad_argument", "unsupported", "failed")
NOT_CONNECTED = "선택한 컴퓨터에 실행기가 연결되어 있지 않습니다."
LOST = "실행기와의 연결이 끊어졌습니다."
FAILED = "실행기가 올바른 결과를 보내지 못했습니다."


class CallError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(eq=False)
class Conn:
    user_id: str
    target: str
    width: int
    height: int
    send: Callable[[dict], Awaitable[None]]
    terminal_input: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)
    pending: dict[str, asyncio.Future] = field(default_factory=dict, init=False)


def deadline_for(tool, target, args):
    if tool == "browse":
        return BROWSE_DEADLINE_S
    seconds = args["timeout_s"] + 15 if tool == "shell" else {"screenshot": 30, "input": 60}[tool]
    return seconds + (120 if target == "local" else 0)


class Hub:
    def __init__(self):
        self._connections = {}
        self._ids = count(1)
        self._watchers = {}

    def add(self, conn):
        key = (conn.user_id, conn.target)
        if key in self._connections:
            return False
        self._connections[key] = conn
        for event in self._watchers.pop(key, ()):
            event.set()
        return True

    def watch(self, user_id, target):
        event = asyncio.Event()
        self._watchers.setdefault((user_id, target), set()).add(event)
        return event

    def unwatch(self, user_id, target, event):
        key = (user_id, target)
        events = self._watchers.get(key)
        if events is not None:
            events.discard(event)
            if not events:
                del self._watchers[key]

    def remove(self, conn):
        key = (conn.user_id, conn.target)
        if self._connections.get(key) is conn:
            del self._connections[key]
        for future in conn.pending.values():
            if not future.done():
                future.set_exception(CallError("executor_lost", LOST))

    def get(self, user_id, target):
        return self._connections.get((user_id, target))

    def status(self, user_id):
        status = {}
        for target in ("local", "workspace"):
            conn = self.get(user_id, target)
            status[target] = {
                "connected": conn is not None,
                "width": conn.width if conn else None,
                "height": conn.height if conn else None,
            }
        return status

    async def call(self, user_id, target, tool, args, deadline_s):
        loop = asyncio.get_running_loop()
        started = loop.time()
        conn = self.get(user_id, target)
        if conn is None:
            raise CallError("not_connected", NOT_CONNECTED)
        locked = False
        sent = False
        command_id = None
        future = None
        outcome = "cancelled"
        try:
            try:
                async with asyncio.timeout_at(started + deadline_s):
                    await conn.lock.acquire()
                    locked = True
                    if self.get(user_id, target) is not conn:
                        raise CallError("not_connected", NOT_CONNECTED)
                    command_id = f"c_{next(self._ids)}"
                    future = loop.create_future()
                    conn.pending[command_id] = future
                    try:
                        await conn.send({"type": "run", "id": command_id, "tool": tool, "args": args})
                    except Exception as exc:
                        raise CallError("executor_lost", LOST) from exc
                    sent = True
                    logger.info("run user=%s target=%s id=%s tool=%s", user_id, target, command_id, tool)
                    result = await future
            except (TimeoutError, asyncio.CancelledError) as exc:
                if sent:
                    with anyio.move_on_after(1, shield=True):
                        try:
                            await conn.send({"type": "cancel", "id": command_id})
                        except (WebSocketDisconnect, RuntimeError):
                            pass
                if isinstance(exc, TimeoutError):
                    raise CallError("timeout", "제한 시간 안에 실행기 결과를 받지 못했습니다.") from exc
                raise
            self._check_result(tool, result)
            outcome = "ok"
            return result
        except CallError as exc:
            outcome = exc.code
            raise
        finally:
            if future is not None:
                conn.pending.pop(command_id, None)
                if not future.done():
                    future.cancel()
                if not future.cancelled():
                    future.exception()
            if locked:
                conn.lock.release()
            if command_id is not None:
                logger.info(
                    "done user=%s target=%s id=%s tool=%s outcome=%s ms=%d",
                    user_id, target, command_id, tool, outcome, (loop.time() - started) * 1000,
                )

    def deliver(self, conn, message):
        future = conn.pending.get(message["id"])
        if future is not None and not future.done():
            future.set_result(message)

    @staticmethod
    def _check_result(tool, result):
        ok = result.get("ok")
        if ok is False:
            code = result.get("error")
            message = result.get("message")
            raise CallError(
                code if code in EXECUTOR_ERRORS else "failed",
                message if isinstance(message, str) else FAILED,
            )
        if ok is not True or not isinstance(result.get("data"), dict):
            raise CallError("failed", FAILED)
        if tool in ("screenshot", "input") and not isinstance(result.get("image"), str):
            raise CallError("failed", FAILED)
