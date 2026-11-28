import base64
import hashlib

import pytest
import sqlalchemy as sa

from conftest import google_reply
from service import google_access
from service.storage import google_writes, tables, users

EVENT = {
    "id": "event1", "summary": "Existing", "location": "Seoul",
    "start": {"dateTime": "2030-01-01T09:00:00+09:00"},
    "end": {"dateTime": "2030-01-01T10:00:00+09:00"},
}
CREATE = {"title": "Meeting", "start": "2030-01-01T00:00:00Z", "end": "2030-01-01T01:00:00Z"}


@pytest.mark.parametrize("scope", ["calendar.readonly", "calendar.events"])
def test_calendar_reads_with_accepted_scope(google_backend, scope):
    g = google_backend
    g.scope = "https://www.googleapis.com/auth/" + scope
    g.handler = lambda *a, **kw: google_reply({"items": [EVENT]})
    result = g.call("calendar_list_events")
    assert result["structuredContent"]["events"][0]["by_skala"] is False
    assert "calendar" in g.store.grant_map(g.owner)


def test_read_with_missing_scope_deletes_only_that_grant(google_backend):
    g = google_backend
    g.scope = "https://www.googleapis.com/auth/gmail.readonly"
    result = g.call("calendar_list_events")
    assert result["isError"]
    assert set(g.store.grant_map(g.owner)) == {"gmail"}


@pytest.mark.parametrize("scope", ["https://www.googleapis.com/auth/calendar.readonly", None, ""])
def test_write_with_missing_scope_keeps_grant(google_backend, scope):
    g = google_backend
    g.scope = scope
    result = g.call("calendar_create_event", **CREATE)
    assert result["isError"]
    assert result["content"][0]["text"].startswith("reconnect_required:")
    assert "calendar" in g.store.grant_map(g.owner)
    assert g.calls == []


@pytest.mark.parametrize("tool,args", [
    ("calendar_create_event", CREATE),
    ("gmail_create_draft", {"to": ["a@example.org"], "body": "hello"}),
])
def test_google_write_403_keeps_grant(google_backend, tool, args):
    g = google_backend
    g.handler = lambda *a, **kw: google_reply(status=403)
    result = g.call(tool, **args)
    assert result["content"][0]["text"].startswith("reconnect_required:")
    assert set(g.store.grant_map(g.owner)) == {"calendar", "gmail"}


def test_event_retry_uses_stable_id_and_conflict_lookup(google_backend):
    g = google_backend
    saved = {}
    inserts = []

    def provider(method, url, **kwargs):
        if method == "POST":
            body = kwargs["json"]
            if body["id"] in saved:
                return google_reply(status=409)
            inserts.append(body)
            saved[body["id"]] = body
            return google_reply(body)
        return google_reply(saved[url.rsplit("/", 1)[1]])

    g.handler = provider
    first, second = [g.call("calendar_create_event", **CREATE, dedupe_key="turn-w1")["structuredContent"] for _ in range(2)]
    expected = ("sk" + base64.b32hexencode(hashlib.sha256(f"{g.owner}|turn-w1".encode()).digest()).decode().lower().rstrip("="))[:32]
    assert first == {
        "id": expected, "title": "Meeting", "start": "2030-01-01T09:00:00.000+09:00",
        "end": "2030-01-01T10:00:00.000+09:00", "all_day": False,
        "location": None, "by_skala": True, "duplicate": False,
    }
    assert second == {**first, "duplicate": True}
    assert len(inserts) == 1
    assert inserts[0]["start"]["timeZone"] == "Asia/Seoul"
    with g.store.engine.connect() as conn:
        assert conn.scalar(sa.select(sa.func.count()).select_from(google_writes)) == 1


@pytest.mark.parametrize("tool", ["calendar_update_event", "calendar_delete_event"])
def test_user_event_needs_approval(google_backend, tool):
    g = google_backend
    g.handler = lambda *a, **kw: google_reply(EVENT)
    result = g.call(tool, event_id="event1")
    assert result["content"][0]["text"].startswith("needs_approval:")
    assert [call[0] for call in g.calls] == ["GET"]


@pytest.mark.parametrize("by_skala", [False, True])
def test_update_patches_only_supplied_fields(google_backend, by_skala):
    g = google_backend
    event = {**EVENT, "extendedProperties": {"private": {"skala": "1" if by_skala else "0"}}}

    def provider(method, url, **kwargs):
        if method == "PATCH":
            assert kwargs["json"] == {"summary": "Changed", "location": None}
            return google_reply({**event, **kwargs["json"]})
        return google_reply(event)

    g.handler = provider
    result = g.call("calendar_update_event", event_id="event1", title="Changed", location=None,
                    approved_at=None if by_skala else "2030-01-01T00:00:00Z")
    assert result["structuredContent"]["title"] == "Changed"
    assert result["structuredContent"]["by_skala"] is by_skala


@pytest.mark.parametrize("method,status", [("GET", 404), ("GET", 410), ("DELETE", 404), ("DELETE", 410), ("DELETE", 204)])
def test_delete_is_idempotent(google_backend, method, status):
    g = google_backend
    g.handler = lambda verb, *a, **kw: google_reply(EVENT if verb != method else None, status if verb == method else 200)
    result = g.call("calendar_delete_event", event_id="event1", approved_at="2030-01-01T00:00:00Z")
    assert result["structuredContent"] == {"id": "event1", "deleted": True, "duplicate": status != 204}


@pytest.mark.parametrize("status", [404, 410])
def test_update_missing_event_is_not_found(google_backend, status):
    g = google_backend
    g.handler = lambda *a, **kw: google_reply(status=status)
    assert g.call("calendar_update_event", event_id="missing")["content"][0]["text"].startswith("not_found:")


@pytest.mark.parametrize("change", [
    {"start": "bad"}, {"end": "bad"}, {"start": "2030-01-01T00:00:00"},
    {"end": "2029-01-01T00:00:00Z"}, {"end": CREATE["start"]},
    {"all_day": True, "start": "20300101", "end": "2030-01-02"},
    {"all_day": True, "start": "2030-02-30", "end": "2030-03-01"},
])
def test_bad_calendar_dates_are_bad_argument(google_backend, change):
    g = google_backend
    result = g.call("calendar_create_event", **{**CREATE, **change})
    assert result["content"][0]["text"].startswith("bad_argument:")
    assert g.calls == []


def test_all_day_event_uses_exclusive_date_end(google_backend):
    g = google_backend
    g.handler = lambda *a, **kw: google_reply({"id": "all_day", **kw["json"]})
    result = g.call("calendar_create_event", title="Day", start="2030-01-01", end="2030-01-02", all_day=True)
    assert result["structuredContent"]["start"] == "2030-01-01"
    assert result["structuredContent"]["end"] == "2030-01-02"
    assert result["structuredContent"]["all_day"] is True


def test_prepare_adds_ledger_to_existing_database(google_backend):
    g = google_backend
    with g.store.engine.begin() as conn:
        google_writes.drop(conn)
    g.store.prepare()
    with g.store.engine.connect() as conn:
        assert conn.scalar(sa.select(users.c.id)) == g.owner
        assert conn.scalar(sa.select(sa.func.count()).select_from(google_writes)) == 0


def test_tools_list_exposes_exact_hidden_arguments(google_backend):
    g = google_backend
    response = g.client.post("/mcp", headers=g.headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = {tool["name"]: tool for tool in response.json()["result"]["tools"]}
    assert len(tools) == 11
    expected = {
        "calendar_create_event": {"dedupe_key"}, "calendar_update_event": {"approved_at"},
        "calendar_delete_event": {"approved_at"}, "gmail_create_draft": {"dedupe_key"},
        "gmail_send_draft": {"dedupe_key", "approved_at"},
    }
    for name, hidden in expected.items():
        assert set(tools[name]["inputSchema"]["properties"]) & {"approved_at", "dedupe_key"} == hidden
        assert tools[name]["annotations"]["readOnlyHint"] is False
        assert tools[name]["annotations"]["destructiveHint"] is (name in {"calendar_delete_event", "gmail_send_draft"})
