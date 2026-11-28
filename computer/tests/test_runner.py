import asyncio
from contextlib import asynccontextmanager

import pytest
import runner

pytestmark = pytest.mark.anyio


class FakeChannel:
    def __init__(self, answer="allow"):
        self.answer = answer
        self.requests = []
        self.started = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.cancel_all_calls = 0

    async def ask(self, kind, summary, for_id):
        self.requests.append((kind, summary, for_id))
        self.started.set()
        if self.answer == "wait":
            try:
                await asyncio.Future()
            finally:
                self.cancelled.set()
        return self.answer

    def cancel_all(self):
        self.cancel_all_calls += 1


class FakeScreen:
    def __init__(self):
        self.calls = []
        self.started = asyncio.Event()
        self.released = asyncio.Event()
        self.wait = False
        self.error = None

    async def capture(self, size):
        self.calls.append(("capture", size))
        self.started.set()
        if self.wait:
            await self.released.wait()
        if self.error:
            raise self.error
        return b"png"

    async def perform(self, args, to_real):
        self.calls.append(("perform", args, to_real(*args["coordinate"])))


@asynccontextmanager
async def _running(target="local", screen=None, channel=None):
    results = asyncio.Queue()

    async def send(result):
        await results.put(result)

    worker = runner.Runner(target, screen, (1512, 982), (1232, 800), channel, send)
    try:
        yield worker, results
    finally:
        if screen is not None:
            screen.released.set()
        worker.drop_all()
        await asyncio.wait_for(worker.close(), 2)


def _request(id="c_1", tool="shell", **args):
    if tool == "shell":
        args = {"command": "printf 한글", "timeout_s": 5, **args}
    return {"type": "run", "id": id, "tool": tool, "args": args}


async def _next(results):
    return await asyncio.wait_for(results.get(), 2)


async def test_r1_approve_shell():
    channel = FakeChannel()
    async with _running(channel=channel) as (worker, results):
        worker.submit(_request())
        result = await _next(results)
        assert channel.requests == [("shell", "printf 한글", "c_1")]
        assert result["ok"] and result["data"]["stdout"] == "한글"


async def test_r2_denial_and_timeout():
    channel = FakeChannel("deny")
    async with _running(channel=channel) as (worker, results):
        worker.submit(_request())
        assert (await _next(results))["error"] == "denied"
        channel.answer = "timeout"
        worker.submit(_request("c_2"))
        assert (await _next(results))["error"] == "approval_timeout"


async def test_r3_cancelled_approval_has_no_result():
    channel = FakeChannel("cancelled")
    async with _running(channel=channel) as (worker, results):
        worker.submit(_request())
        # 다음 요청의 결과로 앞 요청이 결과 없이 끝난 것을 확인합니다.
        worker.submit(_request("c_2", "unknown"))
        assert (await _next(results))["id"] == "c_2"


async def test_r4_summary_length():
    channel = FakeChannel()
    async with _running(screen=FakeScreen(), channel=channel) as (worker, results):
        worker.submit(_request(tool="input", action="type", text="가" * 2_000))
        assert (await _next(results))["error"] == "bad_argument"
        assert channel.requests == []


async def test_r5_unsupported_or_failed_screen():
    channel = FakeChannel()
    async with _running(channel=channel) as (worker, results):
        worker.submit(_request(tool="screenshot"))
        worker.submit(_request("c_2", "input", action="left_click", coordinate=[1, 1]))
        assert (await _next(results))["error"] == "unsupported"
        assert (await _next(results))["error"] == "unsupported"
        assert channel.requests == []
        worker.screen = FakeScreen()
        worker.screen.error = RuntimeError("화면을 읽지 못함")
        worker.submit(_request("c_3", "screenshot"))
        result = await _next(results)
        assert (result["error"], result["message"]) == ("failed", "화면을 읽지 못함")


async def test_r6_input_then_capture(monkeypatch):
    monkeypatch.setattr(runner, "INPUT_SETTLE_S", 0.01)
    screen = FakeScreen()
    async with _running("workspace", screen) as (worker, results):
        args = {"action": "left_click", "coordinate": [616, 400]}
        worker.submit(_request(tool="input", **args))
        result = await _next(results)
        assert screen.calls == [("perform", args, (756, 491)), ("capture", (1232, 800))]
        assert result["image"] == "cG5n"
        assert result["data"] == {"width": 1232, "height": 800}


async def test_r7_cancel_queue_approval_shell_screen_and_unknown(monkeypatch, capsys):
    started = asyncio.Event()
    actual_shell = runner.run_shell

    async def run_shell(*args):
        started.set()
        return await actual_shell(*args)

    monkeypatch.setattr(runner, "run_shell", run_shell)
    channel, screen = FakeChannel("wait"), FakeScreen()
    screen.wait = True
    async with _running(screen=screen, channel=channel) as (worker, results):
        worker.submit(_request())
        worker.submit(_request("c_2"))
        await asyncio.wait_for(channel.started.wait(), 2)
        worker.cancel("c_2")
        worker.cancel("c_1")
        await asyncio.wait_for(channel.cancelled.wait(), 2)
        channel.answer = "allow"
        worker.submit(_request("c_3", command="exec sleep 5"))
        await asyncio.wait_for(started.wait(), 2)
        worker.cancel("c_3")
        worker.submit(_request("c_4", "screenshot"))
        await asyncio.wait_for(screen.started.wait(), 2)
        worker.cancel("c_4")
        worker.cancel("unknown")
        worker.submit(_request("c_5", "unknown"))
        assert results.empty()
        screen.released.set()
        assert (await _next(results))["id"] == "c_5"
        assert results.empty()
    logs = capsys.readouterr().err
    assert "cancel id=c_2" in logs
    assert "unknown" not in [line.rsplit("=", 1)[-1] for line in logs.splitlines() if "cancel " in line]


@pytest.mark.parametrize("phase", ["approval", "screen"])
async def test_r8_drop_all(phase):
    channel = FakeChannel("wait" if phase == "approval" else "allow")
    screen = FakeScreen()
    screen.wait = True
    async with _running(screen=screen, channel=channel) as (worker, results):
        worker.submit(_request(tool="screenshot"))
        worker.submit(_request("c_2"))
        started = channel.started if phase == "approval" else screen.started
        await asyncio.wait_for(started.wait(), 2)
        worker.drop_all()
        assert channel.cancel_all_calls == 1
        if phase == "approval":
            await asyncio.wait_for(channel.cancelled.wait(), 2)
        else:
            assert not screen.released.is_set()
            screen.released.set()
        worker.submit(_request("c_3", "unknown"))
        assert (await _next(results))["id"] == "c_3"
        assert len(channel.requests) == 1
        assert results.empty()


async def test_r9_workspace_runs_as_skala_in_order(monkeypatch):
    calls = []
    finished = []
    actual_shell = runner.run_shell

    async def run_shell(command, timeout_s, as_user):
        calls.append((command, as_user, len(finished)))
        result = await actual_shell(command, timeout_s, None)
        finished.append(command)
        return result

    monkeypatch.setattr(runner, "run_shell", run_shell)
    async with _running("workspace") as (worker, results):
        worker.submit(_request(command="echo 첫째"))
        worker.submit(_request("c_2", command="echo 둘째"))
        assert (await _next(results))["id"] == "c_1"
        assert (await _next(results))["id"] == "c_2"
        assert calls == [("echo 첫째", "skala", 0), ("echo 둘째", "skala", 1)]


async def test_shell_runs_as_seat_user(monkeypatch):
    calls = []

    async def run_shell(command, timeout_s, as_user):
        calls.append(as_user)
        return {"exit_code": 0, "stdout": "", "stderr": "", "timed_out": False, "truncated": False, "duration_ms": 0}

    monkeypatch.setenv("SEAT_USER", "seat4")
    monkeypatch.setattr(runner, "run_shell", run_shell)
    async with _running("workspace") as (worker, results):
        worker.submit(_request(command="id -un"))
        assert (await _next(results))["id"] == "c_1"
        assert calls == ["seat4"]
