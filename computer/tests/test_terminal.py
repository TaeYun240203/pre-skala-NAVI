import asyncio
import errno
import os
import pwd
import re
import shutil
import signal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import terminal

pytestmark = pytest.mark.anyio


class Socket:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.outgoing = asyncio.Queue()

    def __aiter__(self):
        return self

    async def __anext__(self):
        msg = await self.incoming.get()
        if msg is None:
            raise StopAsyncIteration
        return msg

    async def send(self, frame):
        await self.outgoing.put(frame)


async def test_pty_refuses_local_and_root(monkeypatch):
    ws = Socket()
    monkeypatch.setenv("SEAT_USER", "root")
    for target in ("local", "workspace"):
        monkeypatch.setenv("EXECUTOR_TARGET", target)
        await terminal.serve_pty(ws)
    assert ws.outgoing.empty()


@pytest.mark.skipif(not shutil.which("setsid") or os.getuid() == 0, reason="uses a local unprivileged Linux test user")
async def test_pty_interactive_session_resize_and_disconnect(monkeypatch):
    account = pwd.getpwuid(os.getuid())
    monkeypatch.setenv("SEAT_USER", account.pw_name)
    monkeypatch.setenv("EXECUTOR_TARGET", "workspace")
    monkeypatch.setenv("ACCESS_TOKEN", "dummy-test-marker")
    original = asyncio.create_subprocess_exec
    children = []

    async def spawn(*args, user, group, extra_groups, **kwargs):
        assert (user, group, extra_groups) == (account.pw_uid, account.pw_gid, [])
        args = list(args)
        args[-1:-1] = ["--norc", "--noprofile"]
        child = await original(*args, **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(terminal.asyncio, "create_subprocess_exec", spawn)
    ws = Socket()
    async with asyncio.timeout(5):
        session = asyncio.create_task(terminal.serve_pty(ws))
        assert await ws.outgoing.get() == "ready"
        await ws.incoming.put("100 34")
        # Turn off echo to ensure the assertions read command output.
        await ws.incoming.put(b"stty -echo\r")
        await ws.incoming.put(b"cd /tmp; printf 'path:%s;token:%s;' \"$PWD\" \"${ACCESS_TOKEN-unset}\"; stty size\r")
        out = b""
        while b"path:/tmp;token:unset;34 100" not in out:
            out += await ws.outgoing.get()
        await ws.incoming.put(b"sleep 55 & printf 'bg:%d' \"$!\"; sleep 56\r")
        while (match := re.search(rb"bg:([1-9][0-9]*)", out)) is None:
            out += await ws.outgoing.get()
        background_stat = Path("/proc") / match[1].decode() / "stat"
        await ws.incoming.put(None)
        await session
        assert children and children[0].returncode is not None
        while background_stat.exists():
            try:
                if ") Z " in background_stat.read_text():
                    break
            except FileNotFoundError:
                break
            await asyncio.sleep(.01)


async def test_teardown_closes_pidfds_and_waits_even_if_first_sweep_fails(monkeypatch, tmp_path):
    first, exhausted, late = (tmp_path / str(pid) for pid in (101, 102, 103))
    for entry in (first, exhausted, late):
        entry.touch()
    scans = iter(((first, exhausted), (late,)))
    monkeypatch.setattr(Path, "iterdir", lambda _: iter(next(scans)))
    monkeypatch.setattr(os, "getsid", lambda _: 101)
    descriptors = {}
    delivered = []

    def open_job(pid):
        if pid == 102:
            raise OSError(errno.EMFILE, "test descriptor limit")
        fd = os.open(os.devnull, os.O_RDONLY)
        descriptors[fd] = pid
        return fd

    def signal_job(fd, sig):
        delivered.append((descriptors[fd], sig))

    monkeypatch.setattr(os, "pidfd_open", open_job, raising=False)
    monkeypatch.setattr(signal, "pidfd_send_signal", signal_job, raising=False)
    shell = SimpleNamespace(pid=101, returncode=None, send_signal=Mock(), wait=AsyncMock())
    with pytest.raises(OSError) as failure:
        await terminal._hangup(shell, os.getuid())
    assert failure.value.errno == errno.EMFILE
    shell.wait.assert_awaited_once()
    assert delivered == [(101, signal.SIGHUP), (103, signal.SIGKILL)]
    for fd in descriptors:
        with pytest.raises(OSError) as closed:
            os.fstat(fd)
        assert closed.value.errno == errno.EBADF
