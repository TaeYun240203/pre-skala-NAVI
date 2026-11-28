from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from conftest import google_reply
from service import google_access
from service.google_writes import WriteLedger


def test_write_lock_allows_foreign_key_checks():
    statements = []

    @contextmanager
    def begin():
        yield SimpleNamespace(execute=statements.append)

    store = SimpleNamespace(local=False, engine=SimpleNamespace(begin=begin))
    with WriteLedger(store).transaction(1):
        pass

    sql = str(statements[0].compile(dialect=postgresql.dialect()))
    assert sql.endswith("FOR NO KEY UPDATE")


@pytest.mark.parametrize("tool,args,code", [
    ("calendar_create_event", {"title": "Meeting", "start": "2030-01-01T00:00:00Z", "end": "2030-01-01T01:00:00Z"}, "reconnect_required"),
    ("gmail_create_draft", {"to": ["a@example.org"], "body": "Hello"}, "reconnect_required"),
    ("calendar_list_events", {}, "google_error"),
    ("gmail_search", {}, "google_error"),
])
def test_expired_refresh_uses_write_reconnect_only(google_backend, monkeypatch, tool, args, code):
    g = google_backend

    def expired(method, url, **kwargs):
        assert url == google_access.TOKEN_ENDPOINT
        return google_reply({"error": "invalid_grant"}, 400)

    monkeypatch.setattr(google_access.requests, "request", expired)
    result = g.call(tool, **args)

    assert result["isError"]
    assert result["content"][0]["text"].startswith(code + ":")
    remaining = {"gmail"} if tool.startswith("calendar_") else {"calendar"}
    assert set(g.store.grant_map(g.owner)) == remaining


def test_read_validation_keeps_sdk_error(google_backend):
    result = google_backend.call("calendar_list_events", limit=51)

    assert result["isError"]
    assert result["content"][0]["text"].startswith("Error executing tool calendar_list_events:")


def test_write_schemas_keep_argument_bounds(google_backend):
    g = google_backend
    response = g.client.post("/mcp", headers=g.headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/list",
    })
    tools = {tool["name"]: tool["inputSchema"]["properties"] for tool in response.json()["result"]["tools"]}

    assert tools["calendar_create_event"]["title"]["minLength"] == 1
    assert tools["calendar_create_event"]["title"]["maxLength"] == 200
    assert tools["calendar_delete_event"]["event_id"]["pattern"] == r"^[A-Za-z0-9_-]{1,1024}$"
    draft = tools["gmail_create_draft"]
    assert draft["to"]["minItems"] == 1
    assert draft["to"]["maxItems"] == 10
    assert draft["to"]["items"] == {"type": "string", "minLength": 3, "maxLength": 320, "pattern": "@"}
    assert draft["subject"]["maxLength"] == 300
    assert draft["body"]["minLength"] == 1
    assert draft["body"]["maxLength"] == 20000
    assert tools["gmail_send_draft"]["draft_id"]["pattern"] == r"^[A-Za-z0-9_-]{1,256}$"
