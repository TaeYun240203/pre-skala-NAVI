import asyncio
import os
import select
import shlex
import signal
import sys
from contextlib import suppress
from time import monotonic
from types import SimpleNamespace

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


def _exit_source(pid):
    if sys.platform == "linux":
        fd = os.pidfd_open(pid)
        return fd, lambda: os.close(fd)
    queue = select.kqueue()
    try:
        queue.control([select.kevent(
            pid, select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_ONESHOT, select.KQ_NOTE_EXIT,
        )], 0)
    except BaseException:
        queue.close()
        raise
    return queue.fileno(), queue.close


async def _exited(pid, timeout_s=4):
    try:
        source, close = _exit_source(pid)
    except ProcessLookupError:
        return
    loop = asyncio.get_running_loop()
    ready = loop.create_future()
    loop.add_reader(source, lambda: ready.done() or ready.set_result(None))
    try:
        await asyncio.wait_for(ready, timeout_s)
    finally:
        loop.remove_reader(source)
        close()


async def _read_fifo(path, timeout_s=2):
    try:
        return await asyncio.wait_for(asyncio.to_thread(path.read_text), timeout_s)
    except TimeoutError:
        os.close(os.open(path, os.O_WRONLY | os.O_NONBLOCK))
        raise


async def test_s3_timeout_kills_group(tmp_path):
    path, child = tmp_path / "pid", tmp_path / "child"
    command = (
        f'echo $$ > {shlex.quote(str(path))}; trap "wait; exit" TERM; '
        f"sleep 30 & echo $! > {shlex.quote(str(child))}; wait"
    )
    result = await asyncio.wait_for(run_shell(command, 1, None), 4)
    assert result["timed_out"]
    assert result["exit_code"] is None
    for pid_file in (path, child):
        await _exited(int(pid_file.read_text()))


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
    os.mkfifo(path)
    task = asyncio.create_task(run_shell(f"echo $$ > {shlex.quote(str(path))}; exec sleep 30", 30, None))
    try:
        pid = int(await _read_fifo(path))
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    await _exited(pid)


_SECRETS = ("ACCESS_TOKEN", "OPENAI_API_KEY", "VAULT_URL", "WORKSPACE_PROVISION_TOKEN", "SERVER_URL")
_BASH_ADDED = {"PWD", "SHLVL", "_", "OLDPWD", "__CF_USER_TEXT_ENCODING"}


def _env_lines(stdout):
    pairs = (line.split("=", 1) for line in stdout.splitlines() if "=" in line)
    return {name: value for name, value in pairs if name not in _BASH_ADDED}


def _seat_environment(monkeypatch, tmp_path):
    for name in _SECRETS:
        monkeypatch.setenv(name, "시험값")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("DISPLAY", ":3")
    monkeypatch.setenv("XAUTHORITY", "/root/.Xauthority")
    monkeypatch.setenv("SEAT_XAUTHORITY", "/run/seats/3/Xauthority")
    monkeypatch.setenv("SEAT_TMPDIR", str(tmp_path))
    return {
        "PATH": os.environ["PATH"], "LANG": "C.UTF-8", "DISPLAY": ":3",
        "XAUTHORITY": "/run/seats/3/Xauthority", "TMPDIR": str(tmp_path),
    }


_LOCAL_STRIPPED = (
    *_SECRETS, "EXECUTOR_TARGET", "BROWSE_MODEL", "WORKSPACE_ANY", "SEAT_XAUTHORITY", "SEAT_TMPDIR", "SEAT_USER",
)


async def test_local_shell_env_keeps_desktop_env_without_secrets(monkeypatch):
    for name in _LOCAL_STRIPPED:
        monkeypatch.setenv(name, "시험값")
    kept = {"TERM": "xterm-256color", "SHELL": "/bin/zsh", "LC_ALL": "ko_KR.UTF-8", "SSH_AUTH_SOCK": "/tmp/agent"}
    for name, value in kept.items():
        monkeypatch.setenv(name, value)
    result = await run_shell("exec env", 5, None)
    assert result["exit_code"] == 0
    env = _env_lines(result["stdout"])
    assert {name: env.get(name) for name in kept} == kept
    assert env["HOME"] == os.environ["HOME"]
    assert not set(_LOCAL_STRIPPED).intersection(env)


async def test_shell_env_for_seat_user_is_allowlist(monkeypatch, tmp_path):
    import pwd

    import shellrun

    expected = _seat_environment(monkeypatch, tmp_path)
    mine = pwd.getpwuid(os.getuid())
    account = SimpleNamespace(pw_uid=mine.pw_uid, pw_gid=mine.pw_gid, pw_dir=str(tmp_path))
    monkeypatch.setattr(shellrun.pwd, "getpwnam", lambda name: account)
    launched = []
    spawn = shellrun.asyncio.create_subprocess_exec

    async def spawn_as_me(*args, user, group, extra_groups, **kwargs):
        launched.append((user, group, extra_groups))
        return await spawn(*args, **kwargs)

    monkeypatch.setattr(shellrun.asyncio, "create_subprocess_exec", spawn_as_me)
    result = await run_shell("exec env", 5, "seat3")
    assert result["exit_code"] == 0
    assert launched == [(mine.pw_uid, mine.pw_gid, [])]
    assert _env_lines(result["stdout"]) == {**expected, "HOME": str(tmp_path), "USER": "seat3", "LOGNAME": "seat3"}
