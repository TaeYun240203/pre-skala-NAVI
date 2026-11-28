#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///

import asyncio
import grp
import hmac
import json
import os
import pwd
import re
import secrets
import shutil
import signal
import sys
from contextlib import suppress
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

PORT = 8100
USER_ID = re.compile(r"u_[1-9][0-9]{0,18}")
RUN_DIR = Path("/run/seats")
HOME_DIR = Path("/home/seats")
SHARED_TMP = ("/tmp", "/var/tmp", "/dev/shm")
EXECUTOR = "/opt/skala/executor/executor.py"
XDISPLAY = "xdisplay"
DEFAULT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PASSTHROUGH = ("VAULT_URL", "OPENAI_API_KEY", "BROWSE_MODEL")
MAX_HEAD = 16_384
MAX_BODY = 65_536
MAX_TOKEN = 8_192


def log(message):
    print(f"[supervisor] {message}", file=sys.stderr, flush=True)


class SeatError(Exception):
    pass


def seat_user(number):
    return f"seat{number}"


def browse_user(number):
    return f"browse{number}"


def xauthority(number):
    return RUN_DIR / str(number) / "Xauthority"


def seat_tmp(number):
    return RUN_DIR / str(number) / "tmp"


def vnc_socket(number):
    return RUN_DIR / str(number) / "vnc" / "vnc.sock"


def xvfb_argv(number):
    return [
        "Xvfb", f":{number}", "-screen", "0", "1280x800x24",
        "-auth", str(xauthority(number)), "-nolisten", "tcp",
    ]


def openbox_argv(number):
    return ["openbox"]


def x11vnc_argv(number):
    return [
        "x11vnc", "-display", f":{number}", "-auth", str(xauthority(number)),
        "-viewonly", "-nosel", "-shared", "-forever",
        "-rfbport", "0", "-rfbportv6", "-1", "-noipv6", "-unixsock", str(vnc_socket(number)),
    ]


def display_env(number, environ):
    return {
        "PATH": environ.get("PATH") or DEFAULT_PATH,
        "LANG": "C.UTF-8",
        "HOME": "/nonexistent",
        "XDG_CACHE_HOME": "/var/cache/xdisplay",
        "DISPLAY": f":{number}",
        "XAUTHORITY": str(xauthority(number)),
    }


def executor_env(number, user_id, token, environ):
    env = {
        "SERVER_URL": environ["SERVER_URL"],
        "ACCESS_TOKEN": token,
        "EXECUTOR_TARGET": "workspace",
        "DISPLAY": f":{number}",
        "SEAT_USER": seat_user(number),
        "SEAT_BROWSE_USER": browse_user(number),
        "SEAT_HOME": str(HOME_DIR / user_id),
        "SEAT_XAUTHORITY": str(xauthority(number)),
        "SEAT_TMPDIR": str(seat_tmp(number)),
        "VNC_SOCKET": str(vnc_socket(number)),
        "HOME": "/root",
        "PATH": environ.get("PATH") or DEFAULT_PATH,
        "LANG": "C.UTF-8",
    }
    for name in PASSTHROUGH:
        if environ.get(name):
            env[name] = environ[name]
    return env


def _valid_token(token):
    return (
        isinstance(token, str)
        and 0 < len(token) <= MAX_TOKEN
        and all(32 < ord(char) < 127 for char in token)
    )


class Seat:
    def __init__(self, number, user_id):
        self.number = number
        self.user_id = user_id
        self.display = []
        self.executor = None
        self.watcher = None
        self.closing = None
        self.lock = asyncio.Lock()


class Supervisor:
    ready_timeout = 10
    stop_grace = 7
    kill_grace = 2

    def __init__(self, host, environ):
        server_url = environ.get("SERVER_URL", "")
        url = urlsplit(server_url)
        if url.scheme not in ("http", "https") or not url.hostname:
            raise ValueError("SERVER_URL에 HTTP 또는 HTTPS 중계 주소가 필요합니다.")
        raw_max = environ.get("WORKSPACE_MAX_SEATS") or "5"
        if not raw_max.isdigit() or not 1 <= int(raw_max) <= 20:
            raise ValueError("WORKSPACE_MAX_SEATS는 1에서 20 사이의 정수여야 합니다.")
        self.host = host
        self.environ = dict(environ)
        self.max_seats = int(raw_max)
        token = environ.get("WORKSPACE_PROVISION_TOKEN") or ""
        self.provision_token = token.encode() if token else None
        self.seats = {}
        self.lock = asyncio.Lock()
        self.requests = set()
        self.stopping = False

    def authorized(self, headers):
        values = headers.get("x-provision-token", [])
        if self.provision_token is None or len(values) != 1:
            return False
        return hmac.compare_digest(values[0].encode("latin-1"), self.provision_token)

    def find(self, user_id):
        return next((seat for seat in self.seats.values() if seat.user_id == user_id), None)

    async def handle(self, method, target, headers, body):
        path = target.split("?", 1)[0]
        if path == "/healthz":
            if method != "GET":
                return 405, {"detail": "method_not_allowed"}
            return 200, {"seats": len(self.seats)}
        if path != "/seats" and not path.startswith("/seats/"):
            return 404, {"detail": "not_found"}
        if not self.authorized(headers):
            return 401, {"detail": "provision_token_required"}
        if path == "/seats":
            if method == "GET":
                return 200, {"seats": [
                    {
                        "seat": seat.number,
                        "user_id": seat.user_id,
                        "running": seat.executor is not None and seat.executor.returncode is None,
                    }
                    for seat in sorted(self.seats.values(), key=lambda seat: seat.number)
                ]}
            if method == "POST":
                return await self.provision(body)
            return 405, {"detail": "method_not_allowed"}
        if method != "DELETE":
            return 405, {"detail": "method_not_allowed"}
        return await self.delete(path.removeprefix("/seats/"))

    async def provision(self, body):
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return 400, {"detail": "bad_json"}
        if not isinstance(data, dict):
            return 400, {"detail": "bad_json"}
        user_id = data.get("user_id")
        if not isinstance(user_id, str) or not USER_ID.fullmatch(user_id):
            return 400, {"detail": "bad_user_id"}
        if not _valid_token(data.get("access_token")):
            return 400, {"detail": "bad_access_token"}
        token = data["access_token"]
        while True:
            async with self.lock:
                if self.stopping:
                    return 503, {"detail": "shutting_down"}
                seat = self.find(user_id)
                fresh = seat is None
                if fresh:
                    free = [number for number in range(1, self.max_seats + 1) if number not in self.seats]
                    if not free:
                        log(f"seat full user={user_id} max={self.max_seats}")
                        return 503, {"detail": "workspace_full"}
                    seat = Seat(free[0], user_id)
                    self.seats[seat.number] = seat
            if seat.closing is not None:
                await asyncio.shield(seat.closing)
                continue
            async with seat.lock:
                if not fresh:
                    await self.cancel_watcher(seat)
                if seat.closing is not None:
                    continue
                try:
                    await (self.start(seat, token) if fresh else self.replace(seat, token))
                except BaseException as exc:
                    closing = self.close(seat)
                    if not isinstance(exc, Exception):
                        raise
                    error = exc
                else:
                    error = None
            if error is not None:
                log(f"seat start_failed seat={seat.number} user={user_id} reason={type(error).__name__}: {error}")
                await asyncio.shield(closing)
                return 500, {"detail": "seat_start_failed"}
            if fresh:
                log(f"seat created seat={seat.number} user={user_id}")
                return 201, {"seat": seat.number, "status": "created"}
            log(f"seat replaced seat={seat.number} user={user_id}")
            return 200, {"seat": seat.number, "status": "replaced"}

    async def delete(self, user_id):
        if not USER_ID.fullmatch(user_id):
            return 400, {"detail": "bad_user_id"}
        async with self.lock:
            seat = self.find(user_id)
            if seat is None:
                return 404, {"detail": "seat_not_found"}
            closing = self.close(seat)
        await asyncio.shield(closing)
        log(f"seat deleted seat={seat.number} user={user_id}")
        return 200, {"seat": seat.number, "status": "deleted"}

    async def start(self, seat, token):
        number = seat.number
        await self.host.prepare(number, seat.user_id)
        env = display_env(number, self.environ)
        xvfb = await self.host.spawn(xvfb_argv(number), env, XDISPLAY)
        seat.display.append(xvfb)
        await self.wait_ready("display", xvfb, lambda: self.host.display_ready(number))
        for argv in (openbox_argv(number), x11vnc_argv(number)):
            seat.display.append(await self.host.spawn(argv, env, XDISPLAY))
        await self.wait_ready("vnc", seat.display[-1], lambda: self.host.vnc_ready(number))
        await self.start_executor(seat, token)

    async def wait_ready(self, name, process, ready):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.ready_timeout
        while True:
            if process.returncode is not None:
                raise SeatError(f"{name} exited code={process.returncode}")
            if await ready():
                return
            if loop.time() >= deadline:
                raise SeatError(f"{name} not ready within {self.ready_timeout}s")
            await asyncio.sleep(0.1)

    async def start_executor(self, seat, token):
        env = executor_env(seat.number, seat.user_id, token, self.environ)
        seat.executor = await self.host.spawn([EXECUTOR], env, None)
        seat.watcher = asyncio.create_task(self.watch(seat, seat.executor))

    async def replace(self, seat, token):
        await self.stop([seat.executor])
        if seat.executor.returncode is None:
            raise SeatError("old executor did not exit")
        if any(process.returncode is not None for process in seat.display):
            await self.dismantle(seat)
            seat.display, seat.executor = [], None
            await self.start(seat, token)
            return
        await self.start_executor(seat, token)

    async def watch(self, seat, executor):
        waits = [asyncio.ensure_future(process.wait()) for process in (*seat.display, executor)]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()
        if self.seats.get(seat.number) is not seat or seat.executor is not executor or seat.closing is not None:
            return
        which = "executor" if executor.returncode is not None else "display"
        log(f"seat exited seat={seat.number} user={seat.user_id} process={which}")
        await self.teardown(seat)

    async def cancel_watcher(self, seat):
        watcher, seat.watcher = seat.watcher, None
        if watcher is not None and watcher is not asyncio.current_task():
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)

    async def stop(self, processes):
        alive = [process for process in processes if process is not None and process.returncode is None]
        for process in alive:
            with suppress(ProcessLookupError):
                process.terminate()
        alive = await _wait_all(alive, self.stop_grace)
        for process in alive:
            with suppress(ProcessLookupError):
                process.kill()
        await _wait_all(alive, self.kill_grace)

    def close(self, seat):
        if seat.closing is None:
            seat.closing = asyncio.ensure_future(self._teardown(seat))
        return seat.closing

    async def teardown(self, seat):
        await asyncio.shield(self.close(seat))

    async def _teardown(self, seat):
        try:
            async with seat.lock:
                await self.dismantle(seat)
        finally:
            if self.seats.get(seat.number) is seat:
                del self.seats[seat.number]

    async def dismantle(self, seat):
        await self.cancel_watcher(seat)
        await self.stop([seat.executor, *seat.display])
        try:
            await self.host.release(seat.number, seat.user_id)
        except (SeatError, OSError) as exc:
            log(f"seat release_failed seat={seat.number} reason={type(exc).__name__}")

    async def shutdown(self):
        self.stopping = True
        requests = tuple(self.requests)
        for request in requests:
            request.cancel()
        await asyncio.gather(*requests, return_exceptions=True)
        await asyncio.gather(
            *(self.teardown(seat) for seat in tuple(self.seats.values())), return_exceptions=True,
        )


async def _wait_all(processes, timeout):
    if not processes:
        return []
    waits = [asyncio.ensure_future(process.wait()) for process in processes]
    await asyncio.wait(waits, timeout=timeout)
    for wait in waits:
        wait.cancel()
    return [process for process in processes if process.returncode is None]


class Host:
    async def run(self, argv, *, user=None, env=None, data=None, quiet=False, timeout=10):
        output = asyncio.subprocess.DEVNULL if quiet else None
        process = await asyncio.create_subprocess_exec(
            *argv, env=env or {"PATH": DEFAULT_PATH, "LANG": "C.UTF-8"},
            stdin=asyncio.subprocess.DEVNULL if data is None else asyncio.subprocess.PIPE,
            stdout=output, stderr=output, **_identity(user),
        )
        try:
            await asyncio.wait_for(process.communicate(data), timeout)
        except TimeoutError:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
            raise SeatError(f"{argv[0]} timed out") from None
        return process.returncode

    async def check(self, argv, **options):
        if await self.run(argv, **options) != 0:
            raise SeatError(f"{argv[0]} failed")

    async def startup(self):
        RUN_DIR.mkdir(mode=0o755, parents=True, exist_ok=True)
        HOME_DIR.mkdir(mode=0o711, parents=True, exist_ok=True)
        os.chown(HOME_DIR, 0, 0)
        HOME_DIR.chmod(0o711)
        for home in HOME_DIR.iterdir():
            if USER_ID.fullmatch(home.name) and home.is_dir() and not home.is_symlink():
                _park(home)

    async def prepare(self, number, user_id):
        name, uid, home = seat_user(number), 2000 + number, HOME_DIR / user_id
        await self.kill_users(number)
        try:
            grp.getgrnam(name)
        except KeyError:
            await self.check(["groupadd", "--gid", str(uid), name])
        try:
            if pwd.getpwnam(name).pw_dir != str(home):
                await self.check(["usermod", "--home", str(home), name])
        except KeyError:
            await self.check([
                "useradd", "--uid", str(uid), "--gid", name, "--no-create-home",
                "--home-dir", str(home), "--shell", "/bin/bash", name,
            ])
        try:
            pwd.getpwnam(browse_user(number))
        except KeyError:
            await self.check([
                "useradd", "--uid", str(3000 + number), "--gid", name, "--no-create-home",
                "--home-dir", "/nonexistent", "--shell", "/usr/sbin/nologin", browse_user(number),
            ])
        if home.is_symlink():
            raise SeatError("home is a symlink")
        home.mkdir(mode=0o700, exist_ok=True)
        for root, directories, files in os.walk(home):
            for entry in (*directories, *files):
                os.lchown(os.path.join(root, entry), uid, uid)
        os.chown(home, uid, uid)
        home.chmod(0o700)
        profile = home / ".config" / "chromium"
        await self.run(
            ["rm", "-f", "--", *(str(profile / item) for item in ("SingletonCookie", "SingletonLock", "SingletonSocket"))],
            user=name, quiet=True,
        )
        run = RUN_DIR / str(number)
        shutil.rmtree(run, ignore_errors=True)
        _clear_display(number)
        run.mkdir(mode=0o755)
        run.chmod(0o755)
        xdisplay = pwd.getpwnam(XDISPLAY).pw_uid
        _make_dir(seat_tmp(number), uid, uid, 0o700)
        _make_dir(vnc_socket(number).parent, xdisplay, xdisplay, 0o700)
        cookie = xauthority(number)
        command = f"add :{number} . {secrets.token_hex(16)}\n".encode()
        await self.check(["xauth", "-q", "-f", str(cookie), "source", "-"], data=command, quiet=True)
        os.chown(cookie, xdisplay, uid)
        cookie.chmod(0o640)

    async def release(self, number, user_id):
        await self.kill_users(number)
        home = HOME_DIR / user_id
        if home.is_dir() and not home.is_symlink():
            _park(home)
        shutil.rmtree(RUN_DIR / str(number), ignore_errors=True)
        _clear_display(number)
        await self.run([
            "find", *SHARED_TMP, "-xdev", "-mindepth", "1",
            "(", "-user", str(2000 + number), "-o", "-user", str(3000 + number), ")", "-delete",
        ], quiet=True)

    async def kill_users(self, number):
        await self.run(["pkill", "-KILL", "-u", f"{2000 + number},{3000 + number}"], quiet=True)

    async def spawn(self, argv, env, user):
        return await asyncio.create_subprocess_exec(
            *argv, env=env, stdin=asyncio.subprocess.DEVNULL, start_new_session=True, **_identity(user),
        )

    async def vnc_ready(self, number):
        return vnc_socket(number).is_socket()

    async def display_ready(self, number):
        env = {"PATH": DEFAULT_PATH, "XAUTHORITY": str(xauthority(number))}
        try:
            return await self.run(["xdpyinfo", "-display", f":{number}"], env=env, quiet=True, timeout=2) == 0
        except SeatError:
            return False


def _identity(user):
    if user is None:
        return {}
    account = pwd.getpwnam(user)
    return {"user": account.pw_uid, "group": account.pw_gid, "extra_groups": []}


def _park(home):
    os.lchown(home, 0, 0)
    home.chmod(0o700)


def _make_dir(path, uid, gid, mode):
    path.mkdir(mode=mode)
    os.chown(path, uid, gid)
    path.chmod(mode)


def _clear_display(number):
    for path in (Path(f"/tmp/.X{number}-lock"), Path(f"/tmp/.X11-unix/X{number}")):
        path.unlink(missing_ok=True)


def _response(status, payload):
    body = json.dumps(payload).encode()
    head = (
        f"HTTP/1.1 {status} {HTTPStatus(status).phrase}\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    )
    return head.encode("latin-1") + body


async def _read_request(reader):
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
    lines = head.decode("latin-1").split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
        return None
    headers = {}
    for line in lines[1:]:
        if not line:
            continue
        name, separator, value = line.partition(":")
        if not separator:
            return None
        headers.setdefault(name.strip().lower(), []).append(value.strip())
    if "transfer-encoding" in headers:
        return None
    lengths = headers.get("content-length", ["0"])
    if len(lengths) != 1 or not lengths[0].isdigit() or int(lengths[0]) > MAX_BODY:
        return None
    body = await asyncio.wait_for(reader.readexactly(int(lengths[0])), 10)
    return parts[0], parts[1], headers, body


async def start_http(supervisor, host, port):
    async def on_client(reader, writer):
        task = asyncio.current_task()
        supervisor.requests.add(task)
        try:
            try:
                request = await _read_request(reader)
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError, ConnectionError):
                request = None
            if request is None:
                status, payload = 400, {"detail": "bad_request"}
            else:
                try:
                    status, payload = await supervisor.handle(*request)
                except OSError as exc:
                    log(f"request error type={type(exc).__name__}")
                    status, payload = 500, {"detail": "internal_error"}
            writer.write(_response(status, payload))
            with suppress(ConnectionError):
                await writer.drain()
        finally:
            supervisor.requests.discard(task)
            writer.close()

    return await asyncio.start_server(on_client, host, port, limit=MAX_HEAD)


async def serve(supervisor, stop, host="0.0.0.0", port=PORT):
    server = await start_http(supervisor, host, port)
    log(f"listening port={port} max_seats={supervisor.max_seats}")
    await stop.wait()
    log("sigterm")
    server.close()
    await supervisor.shutdown()
    log("exit")


async def _main(supervisor):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, stop.set)
    await supervisor.host.startup()
    await serve(supervisor, stop)


def main():
    try:
        supervisor = Supervisor(Host(), os.environ)
    except ValueError as exc:
        log(f"config error {exc}")
        return 2
    if supervisor.provision_token is None:
        log("WORKSPACE_PROVISION_TOKEN unset; every seat request is rejected")
    asyncio.run(_main(supervisor))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
