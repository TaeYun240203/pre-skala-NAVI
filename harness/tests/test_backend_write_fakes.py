import re

import pytest

from harness.fakes import backend
from harness.fakes.runtime import serve_app
from test_fakes import connect


@pytest.mark.parametrize("recipients,valid", [
    ([], False), (["a@b"] * 11, False), (["ab"], False), (["abc"], False),
    (["a@"], False), (["a@" + "b" * 319], False),
    (["a@b"], True), (["a@" + "b" * 318] * 10, True),
])
@pytest.mark.parametrize("field", ["to", "cc"])
async def test_fake_draft_recipient_bounds(recipients, valid, field):
    args = {"to": ["a@b"], "body": "Hello", field: recipients}
    async with serve_app(backend.create_app(internal_token="t1"), port=0) as base:
        async with connect(base + "/mcp", token="t1") as client:
            result = await client.call_tool("gmail_create_draft", args)
    assert result.is_error is not (valid or (field == "cc" and recipients == []))
    if result.is_error:
        assert result.content[0].text.startswith("bad_argument:")


async def test_fake_ids_remain_valid_for_followup_tools():
    async with serve_app(backend.create_app(internal_token="t1"), port=0) as base:
        async with connect(base + "/mcp", token="t1") as client:
            event = await client.call_tool("calendar_create_event", {
                "title": "Meeting", "start": "2026-11-29", "end": "2026-11-30", "all_day": True, "dedupe_key": "key:with.dots",
            })
            draft = await client.call_tool("gmail_create_draft", {"to": ["a@b"], "body": "Hello", "dedupe_key": "key:with.dots"})
            event_id = event.structured_content["id"]
            draft_id = draft.structured_content["draft_id"]
            updated = await client.call_tool("calendar_update_event", {"event_id": event_id})
            sent = await client.call_tool("gmail_send_draft", {"draft_id": draft_id, "approved_at": "2026-11-29T12:00:00+09:00"})
    assert re.fullmatch(r"[A-Za-z0-9_-]+", event_id) and re.fullmatch(r"[A-Za-z0-9_-]+", draft_id)
    assert not updated.is_error and not sent.is_error


@pytest.mark.parametrize("tool", ["calendar_create_event", "calendar_update_event"])
@pytest.mark.parametrize("times,valid", [
    ({"start": "bad", "end": "bad"}, False),
    ({"start": "2030-01-01T00:00:00", "end": "2030-01-01T01:00:00"}, False),
    ({"start": "2030-01-01T00:00:00+09:00", "end": "2030-01-01T01:00:00"}, False),
    ({"start": "2030-01-01", "end": "2030-01-02"}, False),
    ({"start": "2030-02-30", "end": "2030-03-02", "all_day": True}, False),
    ({"start": "20300101", "end": "20300102", "all_day": True}, False),
    ({"start": "2030-01-01T00:00:00+09:00", "end": "2030-01-02", "all_day": True}, False),
    ({"start": "2030-01-02", "end": "2030-01-01", "all_day": True}, False),
    ({"start": "2030-01-01", "end": "2030-01-01", "all_day": True}, False),
    ({"start": "2030-01-01T00:00:00Z", "end": "2030-01-01T09:00:00+09:00"}, False),
    ({"start": "2030-01-01T01:00:00Z", "end": "2030-01-01T00:00:00Z"}, False),
    ({"start": "2030-01-01T09:00:00+09:00", "end": "2030-01-01T01:00:00Z"}, True),
    ({"start": "2030-01-01", "end": "2030-01-02", "all_day": True}, True),
])
async def test_fake_calendar_date_contract(tool, times, valid):
    args = {"title": "Meeting"} if tool == "calendar_create_event" else {"event_id": "event-1"}
    async with serve_app(backend.create_app(internal_token="t1"), port=0) as base:
        async with connect(base + "/mcp", token="t1") as client:
            result = await client.call_tool(tool, {**args, **times})
    assert result.is_error is not valid
    if valid:
        assert result.structured_content["start"] == times["start"]
        assert result.structured_content["end"] == times["end"]
    else:
        assert result.content[0].text.startswith("bad_argument:")


@pytest.mark.parametrize("patch,valid", [
    ({"start": "2026-11-28T11:00:00+09:00"}, True),
    ({"end": "2026-11-28T11:00:00+09:00"}, True),
    ({"start": "2026-11-28T13:00:00+09:00"}, False),
    ({"end": "2026-11-28T09:00:00+09:00"}, False),
    ({"all_day": True}, False), ({"start": None}, False), ({"end": None}, False), ({"all_day": None}, False),
])
async def test_fake_calendar_update_validates_merged_times(patch, valid):
    async with serve_app(backend.create_app(internal_token="t1"), port=0) as base:
        async with connect(base + "/mcp", token="t1") as client:
            result = await client.call_tool("calendar_update_event", {"event_id": "event-1", **patch})
    assert result.is_error is not valid
    if result.is_error:
        assert result.content[0].text.startswith("bad_argument:")


@pytest.mark.parametrize("tool,args", [
    ("calendar_create_event", {"title": "", "start": "2030-01-01T00:00:00Z", "end": "2030-01-01T01:00:00Z"}),
    ("calendar_update_event", {"event_id": "event-1", "title": ""}),
])
async def test_fake_calendar_schema_errors_use_bad_argument(tool, args):
    async with serve_app(backend.create_app(internal_token="t1"), port=0) as base:
        async with connect(base + "/mcp", token="t1") as client:
            result = await client.call_tool(tool, args)
    assert result.is_error
    assert result.content[0].text.startswith("bad_argument:")
