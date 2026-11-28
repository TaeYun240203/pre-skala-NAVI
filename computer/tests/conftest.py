import asyncio
import json
import threading
from contextlib import contextmanager

import httpx
import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

from app import state
from app.hub import Conn
from app.main import create_app

INTERNAL_TOKEN = "internal-key"
SUPERVISOR_URL = "http://workspace.test"


class FakeSupervisor:
    def __init__(self):
        self.calls = []
        self.status = 201
        self.body = {"seat": 1, "status": "created"}
        self.down = False
        self.on_seat = None

    async def handle(self, request):
        self.calls.append({
            "path": request.url.path,
            "provision_token": request.headers.get("X-Provision-Token"),
            "body": json.loads(request.content),
        })
        if self.down:
            raise httpx.ConnectError("supervisor down", request=request)
        if self.on_seat is not None:
            self.on_seat()
        return httpx.Response(self.status, json=self.body)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def fake_backend_calls():
    return []


@pytest.fixture
def supervisor():
    return FakeSupervisor()


@pytest.fixture
def client(monkeypatch, fake_backend_calls, supervisor):
    monkeypatch.setenv("BACKEND_URL", "http://backend.test")
    monkeypatch.setenv("WORKSPACE_SUPERVISOR_URL", SUPERVISOR_URL)
    monkeypatch.delenv("WORKSPACE_PROVISION_TOKEN", raising=False)
    monkeypatch.delenv("WORKSPACE_START_WAIT_S", raising=False)
    monkeypatch.setenv("APP_TOKEN", "viewer-test")
    monkeypatch.setenv("INTERNAL_TOKEN", INTERNAL_TOKEN)

    async def handle(request):
        if request.url.host == "workspace.test":
            return await supervisor.handle(request)
        authorization = request.headers.get("Authorization")
        fake_backend_calls.append(authorization)
        if authorization in ("Bearer good", "Bearer good2"):
            return httpx.Response(
                200, json={"user_id": "u_1" if authorization == "Bearer good" else "u_2"}
            )
        return httpx.Response(500 if authorization == "Bearer down" else 401)

    with TestClient(create_app()) as test_client:
        replacement = httpx.AsyncClient(transport=httpx.MockTransport(handle), timeout=5)
        monkeypatch.setattr(state, "http", replacement)
        try:
            yield test_client
        finally:
            test_client.portal.call(replacement.aclose)


@contextmanager
def connect(client, token, hello):
    headers = {} if token is None else {"Authorization": token}
    with client.websocket_connect("/computer/v1/connect", headers=headers) as socket:
        if hello is not None:
            socket.send_json(hello)
        yield socket


def assert_rejected(socket, code, close_code):
    message = socket.receive_json()
    assert message["type"] == "error" and message["code"] == code
    assert isinstance(message["message"], str) and message["message"]
    with pytest.raises(WebSocketDisconnect) as exc:
        socket.receive_text()
    assert exc.value.code == close_code


class FakeConn(Conn):
    def __init__(self, hub, user_id="u_1", target="local", width=1280, height=800):
        super().__init__(user_id, target, width, height, self.record)
        self.hub = hub
        self.sent = []
        self.answers = {}
        self.send_error = None
        self.changed = threading.Condition()
        self.sent_once = asyncio.Event()

    async def record(self, message):
        if self.send_error is not None:
            raise self.send_error
        with self.changed:
            self.sent.append(message)
            self.changed.notify_all()
        self.sent_once.set()
        if message["type"] == "run" and message["tool"] in self.answers:
            self.hub.deliver(self, self.result(message["id"], self.answers[message["tool"]]))

    @staticmethod
    def result(command_id, answer):
        return {"type": "result", "id": command_id, **answer}


def mcp_request(name, arguments, user_id):
    version = "2026-07-28"
    method = "tools/call" if name is not None else "tools/list"
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": version,
        "Mcp-Method": method,
        "X-Internal-Token": INTERNAL_TOKEN,
    }
    params = {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": version,
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    }
    if name is not None:
        headers["Mcp-Name"] = name
        params.update(name=name, arguments=arguments)
    if user_id is not None:
        headers["X-User-Id"] = user_id
    return headers, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def mcp_call(client, user_id, name, arguments):
    headers, body = mcp_request(name, arguments, user_id)
    response = client.post("/computer/mcp", headers=headers, json=body)
    assert response.status_code == 200
    return response.json()["result"]


def mcp_list(client):
    return [tool["name"] for tool in mcp_call(client, "u_1", None, None)["tools"]]


def ticket(client, purpose, headers=None):
    if headers is None:
        headers = {
            "X-User-Id": "u_1", "X-App-Token": "viewer-test", "Authorization": "Bearer good"
        }
    return client.post("/workspace/v1/tickets", headers=headers, json={"for": purpose})


def wait_sent(conn, message_type):
    def found():
        return next((message for message in conn.sent if message["type"] == message_type), None)

    with conn.changed:
        message = conn.changed.wait_for(found, timeout=2)
    if message is None:
        pytest.fail(f"기다리던 {message_type} 프레임을 받지 못했습니다.")
    return message
