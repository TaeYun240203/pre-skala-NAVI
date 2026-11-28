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


async def test_fake_ids_remain_valid_for_followup_tools():
    async with serve_app(backend.create_app(internal_token="t1"), port=0) as base:
        async with connect(base + "/mcp", token="t1") as client:
            event = await client.call_tool("calendar_create_event", {
                "title": "Meeting", "start": "2026-11-29", "end": "2026-11-30", "dedupe_key": "key:with.dots",
            })
            draft = await client.call_tool("gmail_create_draft", {"to": ["a@b"], "body": "Hello", "dedupe_key": "key:with.dots"})
            event_id = event.structured_content["id"]
            draft_id = draft.structured_content["draft_id"]
            updated = await client.call_tool("calendar_update_event", {"event_id": event_id})
            sent = await client.call_tool("gmail_send_draft", {"draft_id": draft_id, "approved_at": "2026-11-29T12:00:00+09:00"})
    assert re.fullmatch(r"[A-Za-z0-9_-]+", event_id) and re.fullmatch(r"[A-Za-z0-9_-]+", draft_id)
    assert not updated.is_error and not sent.is_error
