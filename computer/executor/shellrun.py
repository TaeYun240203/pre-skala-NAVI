import asyncio
import os
import pwd
import signal
from contextlib import suppress
from pathlib import Path
from time import monotonic

CAPTURE_LIMIT = 65_536
CHILD_ENV_KEYS = ("PATH", "LANG", "DISPLAY", "XAUTHORITY", "TMPDIR")
LOCAL_STRIPPED_KEYS = {"ACCESS_TOKEN", "SERVER_URL", "EXECUTOR_TARGET", "OPENAI_API_KEY", "VAULT_URL", "BROWSE_MODEL"}
LOCAL_STRIPPED_PREFIXES = ("WORKSPACE_", "SEAT_")
_background_drains = set()


def local_env():
    return {
        name: value for name, value in os.environ.items()
        if name not in LOCAL_STRIPPED_KEYS and not name.startswith(LOCAL_STRIPPED_PREFIXES)
    }


def child_env(*extra_keys):
    seat = {"XAUTHORITY": os.environ.get("SEAT_XAUTHORITY"), "TMPDIR": os.environ.get("SEAT_TMPDIR")}
    env = {}
    for name in (*CHILD_ENV_KEYS, *extra_keys):
        value = seat.get(name) or os.environ.get(name)
        if value:
            env[name] = value
    return env


class Capture:
    def __init__(self):
        self.head = bytearray()
        self.tail = bytearray()
        self.total = 0
        self.frozen = False

    def add(self, chunk):
        if self.frozen:
            return
        self.total += len(chunk)
        head_count = min(CAPTURE_LIMIT - len(self.head), len(chunk))
        self.head.extend(chunk[:head_count])
        self.tail.extend(chunk[head_count:])
        if len(self.tail) > CAPTURE_LIMIT:
            del self.tail[:-CAPTURE_LIMIT]

    async def drain(self, reader):
        while chunk := await reader.read(4_096):
            self.add(chunk)

    def finish(self):
        self.frozen = True
        if self.total > len(self.head) + len(self.tail):
            text = self.head.decode("utf-8", "replace") + self.tail.decode("utf-8", "replace")
        else:
            text = (self.head + self.tail).decode("utf-8", "replace")
        self.head.clear()
        self.tail.clear()
        return clip(text, self.total)


def clip(text, total_bytes):
    if len(text) <= 10_000:
        return text, False
    skipped_bytes = max(0, total_bytes - 2 * CAPTURE_LIMIT)
    omitted = len(text) - 10_000 + skipped_bytes
    return f"{text[:5_000]}\n…({omitted}자 생략)…\n{text[-5_000:]}", True


async def _stop_group(pid):
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = monotonic() + 2
    while monotonic() < deadline:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return
        await asyncio.sleep(0.05)
    with suppress(ProcessLookupError):
        os.killpg(pid, signal.SIGKILL)


def seat_process(as_user):
    account = pwd.getpwnam(as_user)
    env = child_env()
    env.update(HOME=account.pw_dir, USER=as_user, LOGNAME=as_user)
    return {"cwd": account.pw_dir, "env": env, "user": account.pw_uid, "group": account.pw_gid, "extra_groups": []}


async def run_shell(command, timeout_s, as_user):
    options = {"cwd": str(Path.home()), "env": local_env()} if as_user is None else seat_process(as_user)
    started = monotonic()
    launch = asyncio.create_task(asyncio.create_subprocess_exec(
        "/bin/bash", "-c", command,
        start_new_session=True,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **options,
    ))
    cancelled = False
    try:
        process = await asyncio.shield(launch)
    except asyncio.CancelledError:
        cancelled = True
        try:
            process = await launch
        except (OSError, ValueError) as exc:
            raise asyncio.CancelledError from exc

    stdout, stderr = Capture(), Capture()
    drains = {
        asyncio.create_task(stdout.drain(process.stdout)),
        asyncio.create_task(stderr.drain(process.stderr)),
    }
    _background_drains.update(drains)
    for task in drains:
        task.add_done_callback(_background_drains.discard)
    timed_out = False
    try:
        if cancelled:
            raise asyncio.CancelledError
        while process.returncode is None and monotonic() - started < timeout_s:
            await asyncio.sleep(0.05)
        if process.returncode is None:
            timed_out = True
            await _stop_group(process.pid)
        duration_ms = round((monotonic() - started) * 1_000)
        done, _ = await asyncio.wait(drains, timeout=1)
        for task in done:
            task.result()
    except asyncio.CancelledError:
        await _stop_group(process.pid)
        raise
    finally:
        stdout_text, stdout_truncated = stdout.finish()
        stderr_text, stderr_truncated = stderr.finish()
    return {
        "exit_code": None if timed_out else process.returncode,
        "stdout": stdout_text,
        "stderr": stderr_text,
        "timed_out": timed_out,
        "truncated": stdout_truncated or stderr_truncated,
        "duration_ms": duration_ms,
    }
