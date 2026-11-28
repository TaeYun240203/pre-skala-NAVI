import asyncio
import importlib.util
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.anyio

_spec = importlib.util.spec_from_file_location(
    "supervisor", Path(__file__).resolve().parents[1] / "workspace" / "supervisor.py"
)
supervisor = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(supervisor)

PROVISION = "provision-test"
ENV = {
    "SERVER_URL": "http://relay.test",
    "WORKSPACE_PROVISION_TOKEN": PROVISION,
    "PATH": "/usr/bin:/bin",
    "VAULT_URL": "http://vault.test",
    "OPENAI_API_KEY": "openai-test",
    "BROWSE_MODEL": "model-test",
    "UNRELATED_SECRET": "must-not-pass",
}
EXECUTOR_KEYS = {
    "SERVER_URL", "ACCESS_TOKEN", "EXECUTOR_TARGET", "DISPLAY", "SEAT_USER", "SEAT_BROWSE_USER",
    "SEAT_HOME", "SEAT_XAUTHORITY", "SEAT_TMPDIR", "VNC_SOCKET", "HOME", "VAULT_URL",
    "OPENAI_API_KEY", "BROWSE_MODEL", "PATH", "LANG",
}


class FakeProcess:
    def __init__(self, argv, env, user, stubborn):
        self.argv, self.env, self.user = argv, env, user
        self.stubborn = stubborn
        self.signals = []
        self.returncode = None
        self.exited = asyncio.Event()

    def exit(self, code=0):
        if self.returncode is None:
            self.returncode = code
            self.exited.set()

    def terminate(self):
        self.signals.append("term")
        if not self.stubborn:
            self.exit(-15)

    def kill(self):
        self.signals.append("kill")
        self.exit(-9)

    async def wait(self):
        await self.exited.wait()
        return self.returncode


class FakeHost:
    def __init__(self):
        self.spawned = []
        self.events = []
        self.ready = True
        self.crash_on_probe = False
        self.vnc = True
        self.stubborn = False
        self.released = asyncio.Event()

    async def prepare(self, number, user_id):
        self.events.append(("prepare", number, user_id))

    async def spawn(self, argv, env, user):
        alive = [
            process for process in self.executors(env["DISPLAY"]) if process.returncode is None
        ]
        self.events.append(("spawn", argv[0], env["DISPLAY"], len(alive)))
        process = FakeProcess(argv, env, user, self.stubborn and argv[0] == supervisor.EXECUTOR)
        self.spawned.append(process)
        return process

    async def display_ready(self, number):
        if self.crash_on_probe:
            self.named("Xvfb")[-1].exit(1)
        return self.ready

    async def vnc_ready(self, number):
        return self.vnc

    async def release(self, number, user_id):
        self.events.append(("release", number, user_id))
        self.released.set()

    def executors(self, display=None):
        return [
            process for process in self.spawned
            if process.argv[0] == supervisor.EXECUTOR and display in (None, process.env["DISPLAY"])
        ]

    def named(self, name):
        return [process for process in self.spawned if process.argv[0] == name]


def make(host, **overrides):
    sup = supervisor.Supervisor(host, {**ENV, **overrides})
    sup.ready_timeout = 0.3
    sup.stop_grace = 0.05
    sup.kill_grace = 1
    return sup


def auth(token=PROVISION):
    return {"x-provision-token": [token]}


async def post(sup, user_id, token="access-1", headers=None):
    body = json.dumps({"user_id": user_id, "access_token": token}).encode()
    return await sup.handle("POST", "/seats", auth() if headers is None else headers, body)


async def test_create_seat_starts_display_and_executor():
    host = FakeHost()
    sup = make(host)
    assert await post(sup, "u_7") == (201, {"seat": 1, "status": "created"})
    assert [process.argv[0] for process in host.spawned] == [
        "Xvfb", "openbox", "x11vnc", supervisor.EXECUTOR,
    ]
    assert await sup.handle("GET", "/healthz", {}, b"") == (200, {"seats": 1})
    assert await sup.handle("GET", "/seats", auth(), b"") == (
        200, {"seats": [{"seat": 1, "user_id": "u_7", "running": True}]},
    )
    assert host.events[0] == ("prepare", 1, "u_7")


async def test_executor_env_is_exactly_the_seat_keys():
    host = FakeHost()
    sup = make(host)
    await post(sup, "u_7", token="secret-access")
    executor = host.executors()[0]
    assert set(executor.env) == EXECUTOR_KEYS
    assert executor.user is None
    assert executor.env["ACCESS_TOKEN"] == "secret-access"
    assert executor.env["SEAT_USER"] == "seat1" and executor.env["SEAT_BROWSE_USER"] == "browse1"
    assert executor.env["SEAT_HOME"] == "/home/seats/u_7"
    assert executor.env["SEAT_XAUTHORITY"] == "/run/seats/1/Xauthority"
    assert executor.env["SEAT_TMPDIR"] == "/run/seats/1/tmp"
    assert executor.env["VNC_SOCKET"] == "/run/seats/1/vnc/vnc.sock"
    assert executor.env["DISPLAY"] == ":1" and executor.env["HOME"] == "/root"
    for process in host.spawned:
        assert PROVISION not in process.env.values()
        assert "UNRELATED_SECRET" not in process.env
    for name in ("Xvfb", "openbox", "x11vnc"):
        display = host.named(name)[0]
        assert display.user == "xdisplay"
        assert {"ACCESS_TOKEN", "OPENAI_API_KEY", "VAULT_URL"}.isdisjoint(display.env)


async def test_executor_env_omits_unset_passthrough():
    host = FakeHost()
    sup = make(host, VAULT_URL="", OPENAI_API_KEY="", BROWSE_MODEL="")
    await post(sup, "u_7")
    assert set(host.executors()[0].env) == EXECUTOR_KEYS - {"VAULT_URL", "OPENAI_API_KEY", "BROWSE_MODEL"}


async def test_display_arguments_use_cookie_and_unix_socket_only():
    host = FakeHost()
    sup = make(host)
    await post(sup, "u_7")
    await post(sup, "u_8")
    for xvfb in host.named("Xvfb"):
        number = xvfb.argv[1].removeprefix(":")
        assert xvfb.argv[xvfb.argv.index("-auth") + 1] == f"/run/seats/{number}/Xauthority"
        assert "-ac" not in xvfb.argv
        assert xvfb.argv[xvfb.argv.index("-nolisten") + 1] == "tcp"
    for vnc in host.named("x11vnc"):
        number = vnc.argv[vnc.argv.index("-display") + 1].removeprefix(":")
        assert vnc.argv[vnc.argv.index("-auth") + 1] == f"/run/seats/{number}/Xauthority"
        assert vnc.argv[vnc.argv.index("-unixsock") + 1] == f"/run/seats/{number}/vnc/vnc.sock"
        assert "-viewonly" not in vnc.argv and "-nosel" in vnc.argv
        assert vnc.argv[vnc.argv.index("-rfbport") + 1] == "0"
        assert vnc.argv[vnc.argv.index("-rfbportv6") + 1] == "-1" and "-noipv6" in vnc.argv
        assert "-nopw" not in vnc.argv and "-localhost" not in vnc.argv and "-ac" not in vnc.argv
    assert [xvfb.argv[1] for xvfb in host.named("Xvfb")] == [":1", ":2"]


async def test_replace_stops_old_executor_before_starting_new():
    host = FakeHost()
    sup = make(host)
    await post(sup, "u_7", token="access-old")
    old = host.executors()[0]
    assert await post(sup, "u_7", token="access-new") == (200, {"seat": 1, "status": "replaced"})
    new = host.executors()[1]
    assert old.signals == ["term"] and old.returncode is not None
    assert host.events[-1] == ("spawn", supervisor.EXECUTOR, ":1", 0)
    assert new.env["ACCESS_TOKEN"] == "access-new"
    assert len(host.named("Xvfb")) == 1
    assert all(process.returncode is None for process in host.spawned if process is not old)
    assert (await sup.handle("GET", "/seats", auth(), b""))[1]["seats"][0]["running"] is True


async def test_replace_kills_executor_that_ignores_sigterm():
    host = FakeHost()
    host.stubborn = True
    sup = make(host)
    await post(sup, "u_7")
    assert (await post(sup, "u_7"))[0] == 200
    old = host.executors()[0]
    assert old.signals == ["term", "kill"]
    assert host.events[-1] == ("spawn", supervisor.EXECUTOR, ":1", 0)


async def test_replace_after_display_died_rebuilds_seat():
    host = FakeHost()
    sup = make(host)
    await post(sup, "u_7")
    sup.seats[1].watcher.cancel()
    host.named("Xvfb")[0].exit(1)
    assert await post(sup, "u_7") == (200, {"seat": 1, "status": "replaced"})
    assert len(host.named("Xvfb")) == 2
    assert ("release", 1, "u_7") in host.events


class SlowDisplayStopHost(FakeHost):
    def __init__(self):
        super().__init__()
        self.display_term = asyncio.Event()

    async def spawn(self, argv, env, user):
        process = await super().spawn(argv, env, user)
        if argv[0] != supervisor.EXECUTOR:
            def terminate():
                process.signals.append("term")
                self.display_term.set()
            process.terminate = terminate
        return process


async def test_provision_during_teardown_leaves_no_orphan_executor():
    host = SlowDisplayStopHost()
    sup = make(host)
    sup.stop_grace = 0.2
    assert (await post(sup, "u_1"))[0] == 201
    host.executors()[0].exit(1)
    await asyncio.wait_for(host.display_term.wait(), 2)
    response = await asyncio.wait_for(post(sup, "u_1", token="access-2"), 5)
    await asyncio.wait_for(host.released.wait(), 2)
    alive = [process for process in host.executors() if process.returncode is None]
    assert [process.env["ACCESS_TOKEN"] for process in alive] == ["access-2"]
    assert 1 in sup.seats, "live executor without a registered seat"
    assert sup.seats[1].executor is alive[0] and sup.seats[1].closing is None
    assert response == (201, {"seat": 1, "status": "created"})


async def test_sixth_user_gets_workspace_full():
    host = FakeHost()
    sup = make(host)
    for index in range(1, 6):
        assert await post(sup, f"u_{index}") == (201, {"seat": index, "status": "created"})
    assert await post(sup, "u_6") == (503, {"detail": "workspace_full"})
    assert len(host.executors()) == 5
    assert (await post(sup, "u_3"))[0] == 200


async def test_max_seats_from_env():
    host = FakeHost()
    sup = make(host, WORKSPACE_MAX_SEATS="2")
    assert (await post(sup, "u_1"))[0] == 201
    assert (await post(sup, "u_2"))[0] == 201
    assert await post(sup, "u_3") == (503, {"detail": "workspace_full"})


@pytest.mark.parametrize("value", ["0", "21", "x", "-1"])
async def test_bad_max_seats_or_server_url_rejected(value):
    with pytest.raises(ValueError):
        supervisor.Supervisor(FakeHost(), {**ENV, "WORKSPACE_MAX_SEATS": value})
    with pytest.raises(ValueError):
        supervisor.Supervisor(FakeHost(), {**ENV, "SERVER_URL": ""})


async def test_delete_stops_and_frees_seat():
    host = FakeHost()
    sup = make(host)
    await post(sup, "u_7")
    await post(sup, "u_8")
    assert await sup.handle("DELETE", "/seats/u_7", auth(), b"") == (200, {"seat": 1, "status": "deleted"})
    seat_one = [process for process in host.spawned if process.env["DISPLAY"] == ":1"]
    assert all(process.returncode is not None for process in seat_one)
    assert ("release", 1, "u_7") in host.events
    assert await sup.handle("GET", "/healthz", {}, b"") == (200, {"seats": 1})
    assert await sup.handle("DELETE", "/seats/u_7", auth(), b"") == (404, {"detail": "seat_not_found"})
    assert await sup.handle("DELETE", "/seats/x", auth(), b"") == (400, {"detail": "bad_user_id"})
    assert await post(sup, "u_9") == (201, {"seat": 1, "status": "created"})


@pytest.mark.parametrize("headers", [
    {}, auth("wrong"), {"x-provision-token": [PROVISION, PROVISION]}, auth(""),
])
async def test_bad_or_missing_token_is_401(headers):
    host = FakeHost()
    sup = make(host)
    unauthorized = (401, {"detail": "provision_token_required"})
    assert await post(sup, "u_7", headers=headers) == unauthorized
    assert await sup.handle("GET", "/seats", headers, b"") == unauthorized
    assert await sup.handle("DELETE", "/seats/u_7", headers, b"") == unauthorized
    assert host.spawned == []


async def test_unset_provision_token_rejects_everything():
    host = FakeHost()
    sup = make(host, WORKSPACE_PROVISION_TOKEN="")
    assert (await post(sup, "u_7", headers=auth("")))[0] == 401
    assert (await post(sup, "u_7"))[0] == 401
    assert host.spawned == []


@pytest.mark.parametrize("body, detail", [
    (b"not json", "bad_json"),
    (b"\xff\xfe", "bad_json"),
    (b"[]", "bad_json"),
    (b'{"user_id":"u_0","access_token":"a"}', "bad_user_id"),
    (b'{"user_id":"u_01","access_token":"a"}', "bad_user_id"),
    (b'{"user_id":"u_1\\n","access_token":"a"}', "bad_user_id"),
    (b'{"user_id":"../u_1","access_token":"a"}', "bad_user_id"),
    (b'{"user_id":"u_12345678901234567890","access_token":"a"}', "bad_user_id"),
    (b'{"user_id":1,"access_token":"a"}', "bad_user_id"),
    (b'{"user_id":"u_1"}', "bad_access_token"),
    (b'{"user_id":"u_1","access_token":""}', "bad_access_token"),
    (b'{"user_id":"u_1","access_token":"a\\nb"}', "bad_access_token"),
    (b'{"user_id":"u_1","access_token":"a b"}', "bad_access_token"),
])
async def test_malformed_body_is_400(body, detail):
    host = FakeHost()
    sup = make(host)
    assert await sup.handle("POST", "/seats", auth(), body) == (400, {"detail": detail})
    assert host.spawned == []


async def test_executor_exit_frees_seat():
    host = FakeHost()
    sup = make(host)
    await post(sup, "u_7")
    host.executors()[0].exit(1)
    await asyncio.wait_for(host.released.wait(), 2)
    assert sup.seats == {}
    assert all(process.returncode is not None for process in host.spawned)
    assert await post(sup, "u_8") == (201, {"seat": 1, "status": "created"})


async def test_display_exit_frees_seat():
    host = FakeHost()
    sup = make(host)
    await post(sup, "u_7")
    host.named("x11vnc")[0].exit(1)
    await asyncio.wait_for(host.released.wait(), 2)
    assert sup.seats == {}
    assert host.executors()[0].signals == ["term"]


async def test_display_never_ready_fails_bounded():
    host = FakeHost()
    host.ready = False
    sup = make(host)
    status = await asyncio.wait_for(post(sup, "u_7"), 2)
    assert status == (500, {"detail": "seat_start_failed"})
    assert [process.argv[0] for process in host.spawned] == ["Xvfb"]
    assert host.spawned[0].signals == ["term"]
    assert host.events[-1] == ("release", 1, "u_7")
    assert sup.seats == {}


async def test_vnc_socket_never_ready_fails_bounded():
    host = FakeHost()
    host.vnc = False
    sup = make(host)
    assert await asyncio.wait_for(post(sup, "u_7"), 2) == (500, {"detail": "seat_start_failed"})
    assert [process.argv[0] for process in host.spawned] == ["Xvfb", "openbox", "x11vnc"]
    assert all(process.returncode is not None for process in host.spawned)
    assert sup.seats == {}


async def test_display_crash_fails_fast():
    host = FakeHost()
    host.ready = False
    sup = make(host)
    host.crash_on_probe = True
    sup.ready_timeout = 30
    assert await asyncio.wait_for(post(sup, "u_7"), 2) == (500, {"detail": "seat_start_failed"})
    assert sup.seats == {}


async def test_unexpected_start_error_frees_seat_and_stops_processes():
    class BrokenVncHost(FakeHost):
        async def spawn(self, argv, env, user):
            if argv[0] == "x11vnc":
                raise KeyError("xdisplay")
            return await super().spawn(argv, env, user)

    host = BrokenVncHost()
    sup = make(host)
    assert await post(sup, "u_7") == (500, {"detail": "seat_start_failed"})
    assert [process.argv[0] for process in host.spawned] == ["Xvfb", "openbox"]
    assert all(process.returncode is not None for process in host.spawned)
    assert host.events[-1] == ("release", 1, "u_7")
    assert sup.seats == {}


async def test_release_removes_seat_files_from_shared_tmp(tmp_path, monkeypatch):
    class RecordingHost(supervisor.Host):
        def __init__(self):
            self.commands = []

        async def run(self, argv, **options):
            self.commands.append(argv)
            return 0

    monkeypatch.setattr(supervisor, "HOME_DIR", tmp_path / "home")
    monkeypatch.setattr(supervisor, "RUN_DIR", tmp_path / "run")
    monkeypatch.setattr(supervisor, "_clear_display", lambda number: None)
    host = RecordingHost()
    await host.release(3, "u_7")
    assert ["pkill", "-KILL", "-u", "2003,3003"] in host.commands
    assert host.commands[-1] == [
        "find", "/tmp", "/var/tmp", "/dev/shm", "-xdev", "-mindepth", "1",
        "(", "-user", "2003", "-o", "-user", "3003", ")", "-delete",
    ]


async def test_slow_display_of_one_user_does_not_block_another():
    class GatedHost(FakeHost):
        def __init__(self):
            super().__init__()
            self.waiting = asyncio.Event()
            self.gate = asyncio.Event()

        async def display_ready(self, number):
            if number == 1:
                self.waiting.set()
                await self.gate.wait()
            return True

    host = GatedHost()
    sup = make(host)
    slow = asyncio.create_task(post(sup, "u_1"))
    await asyncio.wait_for(host.waiting.wait(), 2)
    assert await asyncio.wait_for(post(sup, "u_2"), 2) == (201, {"seat": 2, "status": "created"})
    assert not slow.done()
    host.gate.set()
    assert await asyncio.wait_for(slow, 2) == (201, {"seat": 1, "status": "created"})


async def test_delete_during_start_stops_everything_started():
    class GatedHost(FakeHost):
        def __init__(self):
            super().__init__()
            self.waiting = asyncio.Event()
            self.gate = asyncio.Event()

        async def vnc_ready(self, number):
            self.waiting.set()
            await self.gate.wait()
            return True

    host = GatedHost()
    sup = make(host)
    starting = asyncio.create_task(post(sup, "u_1"))
    await asyncio.wait_for(host.waiting.wait(), 2)
    deleting = asyncio.create_task(sup.handle("DELETE", "/seats/u_1", auth(), b""))
    host.gate.set()
    assert await asyncio.wait_for(starting, 2) == (201, {"seat": 1, "status": "created"})
    assert await asyncio.wait_for(deleting, 2) == (200, {"seat": 1, "status": "deleted"})
    assert len(host.executors()) == 1
    assert all(process.returncode is not None for process in host.spawned)
    assert sup.seats == {}


async def test_logs_never_contain_tokens(capsys):
    host = FakeHost()
    sup = make(host, WORKSPACE_MAX_SEATS="1")
    await post(sup, "u_7", token="visible-access")
    await post(sup, "u_7", token="visible-access-2")
    await post(sup, "u_8", token="visible-access-3")
    await sup.handle("DELETE", "/seats/u_7", auth(), b"")
    logged = capsys.readouterr().err
    for line in ("seat created seat=1 user=u_7", "seat replaced seat=1 user=u_7",
                 "seat full user=u_8", "seat deleted seat=1 user=u_7"):
        assert line in logged
    assert "visible-access" not in logged and PROVISION not in logged


async def _raw(port, data):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(data)
    await writer.drain()
    response = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    head, _, body = response.partition(b"\r\n\r\n")
    return int(head.split(b" ")[1]), json.loads(body)


def _request(method, path, body=b"", headers=()):
    lines = [f"{method} {path} HTTP/1.1", "Host: test", f"Content-Length: {len(body)}", *headers]
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


async def test_http_surface_and_sigterm_shutdown():
    host = FakeHost()
    sup = make(host)
    stop = asyncio.Event()
    server = await supervisor.start_http(sup, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    body = json.dumps({"user_id": "u_7", "access_token": "a"}).encode()
    token = f"X-Provision-Token: {PROVISION}"
    assert await _raw(port, _request("GET", "/healthz")) == (200, {"seats": 0})
    assert await _raw(port, _request("POST", "/seats", body)) == (401, {"detail": "provision_token_required"})
    assert await _raw(port, _request("POST", "/seats", b"{oops", [token])) == (400, {"detail": "bad_json"})
    assert await _raw(port, b"garbage\r\n\r\n") == (400, {"detail": "bad_request"})
    assert await _raw(port, _request("POST", "/seats", body, [token])) == (201, {"seat": 1, "status": "created"})
    assert await _raw(port, _request("GET", "/nope")) == (404, {"detail": "not_found"})
    server.close()
    await post(sup, "u_8")
    stop.set()
    await asyncio.wait_for(supervisor.serve(sup, stop, "127.0.0.1", 0), 10)
    assert sup.seats == {}
    assert all(process.returncode is not None for process in host.spawned)
    assert await post(sup, "u_9") == (503, {"detail": "shutting_down"})
