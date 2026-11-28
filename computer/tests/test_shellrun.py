import asyncio
import os
import shlex
import signal
from contextlib import suppress
from time import monotonic

import pytest
from shellrun import run_shell

pytestmark = pytest.mark.anyio


async def test_s1_success():
    result = await run_shell("echo 한글", 5, None)
    assert result["exit_code"] == 0
    assert result["stdout"] == "한글\n"
    assert not result["timed_out"]
    assert not result["truncated"]


async def test_s2_stderr_and_nonzero_exit():
    result = await run_shell("echo 오류 >&2; exit 3", 5, None)
    assert result["exit_code"] == 3
    assert result["stderr"] == "오류\n"


async def _group_gone(pid):
    async with asyncio.timeout(2):
        with pytest.raises(ProcessLookupError):
            while True:
                os.killpg(pid, 0)
                await asyncio.sleep(0.02)


async def test_s3_timeout_kills_group(tmp_path):
    path = tmp_path / "pid"
    command = f'echo $$ > {shlex.quote(str(path))}; trap "wait; exit" TERM; sleep 30 & wait'
    result = await asyncio.wait_for(run_shell(command, 1, None), 4)
    assert result["timed_out"]
    assert result["exit_code"] is None
    await _group_gone(int(path.read_text()))


async def test_s4_truncation():
    result = await run_shell("printf '%5000s%20000s%5000s' '' '' '' | tr ' ' x", 5, None)
    assert result["truncated"]
    assert result["stdout"] == "x" * 5_000 + "\n…(20000자 생략)…\n" + "x" * 5_000


async def test_s5_auth_not_in_child_environment(monkeypatch):
    names = ("ACCESS_TOKEN", "SERVER_URL", "EXECUTOR_TARGET")
    for name in names:
        monkeypatch.setenv(name, "시험값")
    result = await run_shell("env | cut -d = -f 1", 5, None)
    assert result["exit_code"] == 0
    assert not set(names).intersection(result["stdout"].splitlines())


async def test_s6_stdin_is_empty():
    result = await asyncio.wait_for(run_shell("cat", 5, None), 1)
    assert result["stdout"] == ""
    assert result["exit_code"] == 0


async def test_s7_child_may_outlive_shell(tmp_path):
    path = tmp_path / "child"
    command = f"sleep 5 & echo $! > {shlex.quote(str(path))}"
    try:
        started = monotonic()
        result = await asyncio.wait_for(run_shell(command, 5, None), 2)
        elapsed = monotonic() - started
        assert result["exit_code"] == 0
        assert elapsed - result["duration_ms"] / 1_000 >= 0.9
        os.kill(int(path.read_text()), 0)
    finally:
        if path.is_file():
            with suppress(ProcessLookupError):
                os.kill(int(path.read_text()), signal.SIGTERM)


async def test_s8_invalid_utf8():
    assert (await run_shell(r"printf '\377'", 5, None))["stdout"] == "\ufffd"


async def test_s9_signal_exit():
    assert (await run_shell("kill -TERM $$", 5, None))["exit_code"] == -15


async def test_s10_cancellation_kills_group(tmp_path):
    path = tmp_path / "pid"
    task = asyncio.create_task(run_shell(f"echo $$ > {shlex.quote(str(path))}; exec sleep 30", 30, None))
    try:
        async with asyncio.timeout(2):
            while not path.exists() or not path.stat().st_size:
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    await _group_gone(int(path.read_text()))
