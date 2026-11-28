import asyncio
import base64
import os
import sys
from collections import deque
from functools import partial
from time import monotonic

import browse
import scale
import wire
from shellrun import run_shell

INPUT_SETTLE_S = 2.0


def _summary(tool, args):
    if tool == "shell":
        return "shell", args["command"]
    if tool == "screenshot":
        return "computer", "현재 화면을 찍어 mr.skala에 공유합니다."
    action = args["action"]
    if action in ("type", "key"):
        detail = args["text"]
    else:
        x, y = args["coordinate"]
        detail = f"{x},{y}"
        if action == "left_click_drag":
            start_x, start_y = args["start_coordinate"]
            detail = f"{start_x},{start_y} → {detail}"
        if action == "scroll":
            detail = f"{args['scroll_direction']} {args['scroll_amount']} @ {detail}"
    return "computer", f"{action} {detail}\n입력이 끝나면 화면을 찍어 공유합니다."


class Runner:
    def __init__(self, target, screen, real_size, model_size, channel, send):
        self.target = target
        self.screen = screen
        self.model_size = model_size
        self.to_real = partial(scale.to_real, real_size=real_size, model_size=model_size)
        self.channel = channel
        self.send = send
        self._queue = deque()
        self._pending = asyncio.Event()
        self._active_id = None
        self._operation = None
        self._phase = None
        self._discard = False
        self._closing = False
        self._worker = asyncio.create_task(self._work())

    def submit(self, request):
        if not self._closing:
            self._queue.append(request)
            self._pending.set()

    def cancel(self, id):
        if id == self._active_id and not self._discard:
            self._discard = True
            if self._phase != "screen":
                self._operation.cancel()
            print(f"[run] cancel id={id}", file=sys.stderr)
            return
        for request in self._queue:
            if request["id"] == id:
                self._queue.remove(request)
                print(f"[run] cancel id={id}", file=sys.stderr)
                break

    def drop_all(self):
        self._queue.clear()
        if self.channel is not None:
            self.channel.cancel_all()
        if self._active_id is not None:
            self.cancel(self._active_id)

    async def close(self):
        self._closing = True
        self._pending.set()
        await self._worker

    async def _work(self):
        while not self._closing:
            if not self._queue:
                self._pending.clear()
                await self._pending.wait()
                continue
            request = self._queue.popleft()
            self._active_id = request["id"]
            self._discard = False
            self._phase = None
            started = monotonic()
            print(f"[run] start id={self._active_id} tool={request['tool']}", file=sys.stderr)
            self._operation = asyncio.create_task(self._execute(request))
            try:
                result = await self._operation
                if result is not None and not self._discard:
                    ok = str(result["ok"]).lower()
                    ms = round((monotonic() - started) * 1_000)
                    print(f"[run] done id={self._active_id} ok={ok} ms={ms}", file=sys.stderr)
                    await self.send(result)
            except asyncio.CancelledError:
                if not self._discard:
                    raise
            finally:
                self._active_id = self._operation = None

    async def _execute(self, request):
        id, tool, args = request["id"], request["tool"], request["args"]
        try:
            wire.check_args(tool, args, self.target)
            if tool == "browse":
                reply = await browse.run(args)
                if reply["ok"]:
                    return wire.result_ok(id, reply["data"])
                return wire.result_error(id, reply["error"], reply["message"])
            if tool != "shell" and self.screen is None:
                raise wire.ArgProblem("unsupported", "이 환경에서는 화면을 사용할 수 없습니다.")
            if self.target == "local":
                if self.channel is None:
                    raise wire.ArgProblem("unsupported", "데스크톱에서 승인을 받을 수 없습니다.")
                kind, summary = _summary(tool, args)
                if len(summary) > 2_000:
                    raise wire.ArgProblem("bad_argument", "승인 요청은 2,000자까지 보낼 수 있습니다.")
                answer = await self.channel.ask(kind, summary, for_id=id)
                if answer == "cancelled" or self._discard:
                    return None
                if answer == "deny":
                    return wire.result_error(id, "denied", "이 요청이 거절되었습니다.")
                if answer == "timeout":
                    return wire.result_error(id, "approval_timeout", "정해진 시간 안에 승인을 받지 못했습니다.")
                if answer != "allow":
                    return None
            if tool == "shell":
                as_user = os.environ.get("SEAT_USER", "skala") if self.target == "workspace" else None
                data = await run_shell(args["command"], args["timeout_s"], as_user)
                return wire.result_ok(id, data)

            self._phase = "screen"
            if tool == "input":
                await self.screen.perform(args, self.to_real)
                await asyncio.sleep(INPUT_SETTLE_S)
            png = await self.screen.capture(self.model_size)
            width, height = self.model_size
            image = base64.b64encode(png).decode("ascii")
            return wire.result_ok(id, {"width": width, "height": height}, image)
        except wire.ArgProblem as problem:
            return wire.result_error(id, problem.code, problem.message)
        except (OSError, LookupError, RuntimeError, ValueError, TypeError) as problem:
            return wire.result_error(id, "failed", str(problem))
