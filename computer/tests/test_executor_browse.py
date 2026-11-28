import asyncio
import getpass
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import browse
import pytest
import runner
import wire

pytestmark = pytest.mark.anyio

STUB = Path(__file__).parent / "fixtures" / "browse_stub" / "run_child.py"
USERNAME, PASSWORD = "user-fixture", "pw-fixture-1"
VALUES = {"{{vault:v_7.username}}": USERNAME, "{{vault:v_7.password}}": PASSWORD}
TASK = "{{vault:v_7.username}}와 {{vault:v_7.password}}로 로그인하고 제목을 알려 줘"


class FakeVault:
    def __init__(self):
        self.requests = []
        self.status = 200
        vault = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                vault.requests.append((self.path, self.headers["Authorization"], body))
                if vault.status != 200:
                    payload = {"detail": "unauthorized"}
                else:
                    payload = {"values": {p: VALUES[p] for p in body["placeholders"]}}
                data = json.dumps(payload).encode()
                self.send_response(vault.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


@pytest.fixture
def vault(monkeypatch, tmp_path):
    fake = FakeVault()
    seat = tmp_path / "seat"
    seat.mkdir()
    for name, value in {
        "SEAT_BROWSE_USER": getpass.getuser(),
        "SEAT_TMPDIR": str(seat / "tmp"),
        "SEAT_XAUTHORITY": str(seat / "Xauthority"),
        "DISPLAY": ":3",
        "VAULT_URL": fake.url,
        "ACCESS_TOKEN": "token-fixture",
        "OPENAI_API_KEY": "key-fixture",
        "BROWSE_MODEL": "model-fixture",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(browse, "CHILD_COMMAND", [sys.executable, str(STUB)])
    fake.home = seat / "browse"
    yield fake
    fake.close()


def _args(task=TASK, placeholders=tuple(VALUES)):
    return {"task": task, "site": "Login.Example.test/path", "placeholders": list(placeholders)}


def _agent(vault):
    return json.loads((vault.home / "agent.json").read_text(encoding="utf-8"))


def _no_values(text):
    return USERNAME not in text and PASSWORD not in text


async def test_browse_resolves_and_runs_agent(vault):
    reply = await browse.run(_args())
    assert reply == {"ok": True, "data": {"result": "로그인 완료"}}
    [(path, authorization, body)] = vault.requests
    assert path == "/vault/v1/resolve" and authorization == "Bearer token-fixture"
    assert body == {"origin": "https://login.example.test", "placeholders": list(VALUES)}
    agent = _agent(vault)
    assert agent["sensitive_data"] == {
        "https://login.example.test": {"v_7_username": USERNAME, "v_7_password": PASSWORD}
    }
    assert agent["task"] == "<secret>v_7_username</secret>와 <secret>v_7_password</secret>로 로그인하고 제목을 알려 줘"
    assert agent["browser"] == {
        "executable_path": browse_child_chromium(),
        "headless": False,
        "user_data_dir": str(vault.home / "chromium"),
        "allowed_domains": ["https://login.example.test"],
    }
    assert agent["kind"] == "chromium" and agent["model"] == "model-fixture"
    assert agent["options"] == {"use_vision": False, "judge": False}


def browse_child_chromium():
    import browse_child

    return browse_child.CHROMIUM


async def test_browse_child_env_is_allowlisted(vault):
    await browse.run(_args(placeholders=()))
    env = set(_agent(vault)["env"])
    allowed = {"PATH", "LANG", "DISPLAY", "XAUTHORITY", "HOME", "TMPDIR", "OPENAI_API_KEY", "BROWSE_MODEL",
               "ANONYMIZED_TELEMETRY", "BROWSER_USE_NO_UPDATE_CHECK"}
    assert {"HOME", "TMPDIR", "XAUTHORITY", "OPENAI_API_KEY", "BROWSE_MODEL"} <= env
    assert not {"ACCESS_TOKEN", "VAULT_URL", "SEAT_BROWSE_USER", "PYTHONPATH"} & env
    assert env - allowed <= {"__CF_USER_TEXT_ENCODING", "LC_CTYPE"}
    assert vault.requests == []


async def test_browse_resolve_denied(vault):
    vault.status = 401
    reply = await browse.run(_args())
    assert reply["ok"] is False and reply["error"] == "failed"
    assert "401" in reply["message"] and _no_values(json.dumps(reply, ensure_ascii=False))
    assert not (vault.home / "agent.json").exists()


async def test_browse_agent_error(vault):
    for marker, message in (("STUB:raise", "stub agent failed"), ("STUB:incomplete", "stub stopped")):
        reply = await browse.run(_args(task=f"{TASK} {marker}"))
        assert reply == {"ok": False, "error": "failed", "message": message}


async def test_browse_child_timeout(vault, monkeypatch):
    monkeypatch.setattr(browse, "CHILD_DEADLINE_S", 1)
    reply = await browse.run(_args(task=f"{TASK} STUB:hang"))
    assert reply["ok"] is False and reply["error"] == "failed" and "1초" in reply["message"]


async def test_browse_result_is_masked(vault):
    reply = await browse.run(_args(task=f"{TASK} STUB:echo"))
    assert reply == {"ok": True, "data": {"result": "typed *** and ***"}}


async def test_browse_bad_placeholder_and_site(vault):
    for args in (_args(placeholders=["{{vault:v_7.pin}}"]), {**_args(), "site": "ftp://example.test"}):
        reply = await browse.run(args)
        assert reply["ok"] is False and reply["error"] == "failed"
    assert vault.requests == []


def test_wire_browse_only_for_workspace():
    for target in (None, "local"):
        with pytest.raises(wire.ArgProblem) as error:
            wire.check_args("browse", _args(), target)
        assert error.value.code == "unsupported"
    wire.check_args("browse", _args(), "workspace")
    for bad in ({**_args(), "task": ""}, {**_args(), "site": 3}, {**_args(), "placeholders": "x"},
                {**_args(), "placeholders": [1]}):
        with pytest.raises(wire.ArgProblem) as error:
            wire.check_args("browse", bad, "workspace")
        assert error.value.code == "bad_argument"


async def test_runner_dispatches_browse(vault):
    results = asyncio.Queue()
    worker = runner.Runner("workspace", None, (1280, 800), (1280, 800), None, results.put)
    try:
        worker.submit({"type": "run", "id": "b_1", "tool": "browse", "args": _args()})
        result = await asyncio.wait_for(results.get(), 10)
    finally:
        await asyncio.wait_for(worker.close(), 2)
    assert result == {"type": "result", "id": "b_1", "ok": True, "data": {"result": "로그인 완료"}}
