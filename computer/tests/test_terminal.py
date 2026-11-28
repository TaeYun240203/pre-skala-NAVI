import asyncio
import os
import pwd
import re
import shutil
from pathlib import Path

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
