"""Interactive workspace terminal using the same restricted seat identity as shellrun."""
import asyncio
import errno
import os
import signal
import struct
import termios
from contextlib import suppress
from fcntl import ioctl
from pathlib import Path

from shellrun import seat_process


def _resize(fd, cols, rows):
    ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


async def _ready(fd, *, writing=False):
    loop = asyncio.get_running_loop()
    ready = loop.create_future()
    add = loop.add_writer if writing else loop.add_reader
    remove = loop.remove_writer if writing else loop.remove_reader

    def wake():
        if not ready.done():
            ready.set_result(None)

    add(fd, wake)
    try:
        await ready
    finally:
        remove(fd)


async def _forward(ws, master):
    async def output():
        while True:
            await _ready(master)
            try:
                data = os.read(master, 16_384)
            except BlockingIOError:
                continue
            except OSError as exc:
                if exc.errno == errno.EIO:  # Linux PTY slave closed.
                    return
                raise
            if not data:
                return
            await ws.send(data)

    async def input_frames():
        async for frame in ws:
            if isinstance(frame, bytes) and len(frame) <= 16_384:
                data = memoryview(frame)
                while data:
                    await _ready(master, writing=True)
                    try:
                        data = data[os.write(master, data):]
                    except BlockingIOError:
                        continue
            elif isinstance(frame, str) and len(frame) <= 7:
                size = frame.split(" ")
                if len(size) != 2 or not all(v.isascii() and v.isdigit() and 1 <= int(v) <= 500 for v in size):
                    return
                _resize(master, *map(int, size))
            else:
                return

    directions = [asyncio.create_task(output()), asyncio.create_task(input_frames())]
    try:
        finished, _ = await asyncio.wait(directions, return_when=asyncio.FIRST_COMPLETED)
        for task in finished:
            task.result()
    finally:
        for task in directions:
            task.cancel()
        await asyncio.gather(*directions, return_exceptions=True)


def _job_fds(session, uid):
    # Interactive bash gives each job a separate process group. Keep pidfds
    # for this seat/session only so shutdown cannot signal a recycled PID.
    jobs = []
    for path in Path("/proc").iterdir():
        if not path.name.isdigit():
            continue
        pid = int(path.name)
        try:
            if path.stat().st_uid != uid or os.getsid(pid) != session:
                continue
            fd = os.pidfd_open(pid)
            try:
                if os.getsid(pid) == session:
                    jobs.append(fd)
                    continue
            except ProcessLookupError:
                pass
            os.close(fd)
        except (ProcessLookupError, FileNotFoundError):
            continue
    return jobs


async def _hangup(process, jobs):
    try:
        for fd in jobs:
            with suppress(ProcessLookupError):
                signal.pidfd_send_signal(fd, signal.SIGHUP)
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.send_signal(signal.SIGHUP)
            try:
                await asyncio.wait_for(process.wait(), 1)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        for fd in jobs:
            with suppress(ProcessLookupError):
                signal.pidfd_send_signal(fd, signal.SIGKILL)
    finally:
        for fd in jobs:
            os.close(fd)


async def serve_pty(ws):
    seat = os.environ.get("SEAT_USER")
    if not seat or os.environ.get("EXECUTOR_TARGET") != "workspace":
        return
    try:
        options = seat_process(seat)
    except KeyError:
        return
    if options["user"] == 0:
        return
    options["env"]["TERM"] = "xterm-256color"
    master, slave = os.openpty()
    process = None
    try:
        try:
            os.set_blocking(master, False)
            _resize(slave, 80, 24)
            # Linux util-linux establishes this seat's own controlling terminal.
            launch = asyncio.create_task(asyncio.create_subprocess_exec(
                "/usr/bin/setsid", "--ctty", "/bin/bash", "-i",
                stdin=slave, stdout=slave, stderr=slave, **options,
            ))
            try:
                process = await asyncio.shield(launch)
            except asyncio.CancelledError:
                process = await launch
                raise
        finally:
            os.close(slave)
        await ws.send("ready")
        await _forward(ws, master)
    finally:
        try:
            jobs = _job_fds(process.pid, options["user"]) if process else []
        finally:
            os.close(master)
        if process is not None:
            cleanup = asyncio.create_task(_hangup(process, jobs))
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                await cleanup
                raise
