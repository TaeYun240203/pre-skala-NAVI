import os

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.main import create_app

LOCAL_DATABASE_URL = "postgresql://postgres:postgres@localhost:5433/postgres"
PROTOCOL_VERSION = "2026-07-28"
INTERNAL_TOKEN = "test-internal-token"

if not os.environ.get("DATABASE_URL"):
    os.environ["DATABASE_URL"] = LOCAL_DATABASE_URL
os.environ["HARNESS_TRIGGER_URL"] = ""
os.environ["BACKEND_URL"] = ""
os.environ.pop("APP_TOKEN", None)
os.environ["INTERNAL_TOKEN"] = INTERNAL_TOKEN


@pytest.fixture
def client():
    app = create_app()
    with TestClient(app) as test_client:
        with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
            conn.execute("TRUNCATE chat.messages")
        yield test_client


def send(client, user_id, text, client_id, reply_to=None):
    return client.post(
        "/chat/v1/messages",
        headers={"X-User-Id": user_id},
        json={"text": text, "client_id": client_id, "reply_to": reply_to},
    )


def _meta():
    return {
        "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
        "io.modelcontextprotocol/clientCapabilities": {},
    }


def mcp_request(name, arguments, user_id):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": PROTOCOL_VERSION,
        "Mcp-Method": "tools/call",
        "Mcp-Name": name,
        "X-Internal-Token": INTERNAL_TOKEN,
    }
    if user_id is not None:
        headers["X-User-Id"] = user_id
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments, "_meta": _meta()},
    }
    return headers, body


def mcp_call(client, user_id, name, arguments):
    headers, body = mcp_request(name, arguments, user_id)
    return client.post("/chat/mcp", headers=headers, json=body).json()["result"]


def mcp_list(client):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": PROTOCOL_VERSION,
        "Mcp-Method": "tools/list",
        "X-Internal-Token": INTERNAL_TOKEN,
    }
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": _meta()}}
    result = client.post("/chat/mcp", headers=headers, json=body).json()["result"]
    return [tool["name"] for tool in result["tools"]]
