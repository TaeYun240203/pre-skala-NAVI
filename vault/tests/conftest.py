import base64
import json
import os

import httpx
import pytest
from fastapi.testclient import TestClient
from psycopg import connect

from app import state
from app.db import item_ref
from app.main import create_app
from app.secret import seal
from app.timeutil import now

TEST_KEY = bytes(range(32))
os.environ.setdefault(
    "DATABASE_URL", "postgresql://postgres:postgres@localhost:5434/postgres"
)
os.environ["VAULT_KEY"] = base64.b64encode(TEST_KEY).decode("ascii")
os.environ["BACKEND_URL"] = "http://backend.test"
os.environ["COMPUTER_BROWSE_URL"] = "http://relay.test/computer/browse"
os.environ.pop("APP_TOKEN", None)
INTERNAL_TOKEN = "internal-token-for-tests"
os.environ["INTERNAL_TOKEN"] = INTERNAL_TOKEN

_AUTHORIZATION = {"u_1": "Bearer token-u1", "u_2": "Bearer token-u2"}
_FIELDS = {
    "login": ("username", "password", "totp_seed", "payment_password"),
    "card": ("card_number", "card_expiry", "card_cvc", "card_holder"),
}
_MCP_VERSION = "2026-07-28"


class _Peer:
    def __init__(self, answer):
        self.requests = []
        self.answer_with(answer)

    def __call__(self, request):
        self.requests.append(request)
        return self._answer(request)

    def answer_with(self, answer):
        self._answer = answer

    def reply(self, status_code, body):
        if isinstance(body, bytes):
            content, headers = body, None
        else:
            content = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers = {"Content-Type": "application/json"}

        def answer(_request):
            return httpx.Response(status_code, content=content, headers=headers)

        self.answer_with(answer)

    def fail(self, error):
        def answer(_request):
            raise error

        self.answer_with(answer)


@pytest.fixture
def backend():
    def answer(request):
        authorization = request.headers.get("Authorization")
        for user_id, token in _AUTHORIZATION.items():
            if authorization == token:
                return httpx.Response(
                    200,
                    json={
                        "user_id": user_id,
                        "name": "시험 사용자",
                        "email": f"{user_id}@example.test",
                        "picture": None,
                        "plan": "free",
                        "profile": {"age": None, "phone": None, "income": None},
                    },
                )
        return httpx.Response(401, json={"detail": "unauthorized"})

    return _Peer(answer)


@pytest.fixture
def relay():
    return _Peer(
        lambda _request: httpx.Response(200, json={"ok": True, "result": "가짜 결과"})
    )


@pytest.fixture
def client(monkeypatch, backend, relay):
    def answer(request):
        if request.url.host == "backend.test":
            return backend(request)
        if request.url.host == "relay.test":
            return relay(request)
        pytest.fail(f"시험에서 예상하지 않은 호스트입니다. {request.url.host}")

    with TestClient(create_app()) as client:
        with connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
            conn.execute("TRUNCATE vault.items")
        mock_http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        monkeypatch.setattr(state, "http", mock_http)
        try:
            yield client
        finally:
            client.portal.call(mock_http.aclose)


def app_headers(user_id):
    return {"X-User-Id": user_id, "Authorization": _AUTHORIZATION[user_id]}


def mcp_request(tool_name, arguments, user_id):
    headers, body = _mcp_request("tools/call")
    headers["Mcp-Name"] = tool_name
    if user_id is not None:
        headers["X-User-Id"] = user_id
    body["params"].update(name=tool_name, arguments=arguments)
    return headers, body


def _mcp_request(method):
    return (
        {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": _MCP_VERSION,
            "Mcp-Method": method,
            "X-Internal-Token": INTERNAL_TOKEN,
        },
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": {
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": _MCP_VERSION,
                    "io.modelcontextprotocol/clientCapabilities": {},
                }
            },
        },
    )


def mcp_call(client, user_id, tool_name, arguments):
    headers, body = mcp_request(tool_name, arguments, user_id)
    return client.post("/vault/mcp", headers=headers, json=body).json()["result"]


def mcp_tools(client):
    headers, body = _mcp_request("tools/list")
    return client.post("/vault/mcp", headers=headers, json=body).json()["result"][
        "tools"
    ]


def mcp_list(client):
    return [tool["name"] for tool in mcp_tools(client)]


def put_row(user_id, kind, site, label, values):
    fields = [field for field in _FIELDS[kind] if field in values]
    hint = values["card_number"][-4:] if kind == "card" else None
    sealed = seal(state.settings.vault_key, user_id, kind, site, values)
    with connect(os.environ["DATABASE_URL"]) as conn:
        row = conn.execute(
            """
            INSERT INTO vault.items (user_id, kind, site, label, fields, hint, sealed, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
            """,
            (user_id, kind, site, label, fields, hint, sealed, now()),
        ).fetchone()
    return item_ref(row[0])
