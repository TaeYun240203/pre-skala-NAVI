import pytest

from conftest import google_reply

CREATE = {"title": "Meeting", "start": "2030-01-01T00:00:00Z", "end": "2030-01-01T01:00:00Z"}
DRAFT = {"to": ["a@example.org"], "body": "Hello"}


@pytest.mark.parametrize("name,args", [
    ("calendar_create_event", {**CREATE, "title": ""}),
    ("calendar_create_event", {**CREATE, "title": "x" * 201}),
    ("calendar_create_event", {**CREATE, "location": "x" * 501}),
    ("calendar_create_event", {**CREATE, "description": "x" * 4001}),
    ("calendar_create_event", {**CREATE, "dedupe_key": "x" * 201}),
    ("calendar_create_event", {**CREATE, "dedupe_key": "../../x"}),
    ("calendar_update_event", {"event_id": "../x"}),
    ("calendar_delete_event", {"event_id": "../x"}),
    ("gmail_create_draft", {**DRAFT, "to": []}),
    ("gmail_create_draft", {**DRAFT, "to": ["a@example.org"] * 11}),
    ("gmail_create_draft", {**DRAFT, "to": ["invalid"]}),
    ("gmail_create_draft", {**DRAFT, "to": ["x" * 320 + "@"]}),
    ("gmail_create_draft", {**DRAFT, "cc": ["invalid"]}),
    ("gmail_create_draft", {**DRAFT, "cc": ["a@example.org"] * 11}),
    ("gmail_create_draft", {**DRAFT, "subject": "x" * 301}),
    ("gmail_create_draft", {**DRAFT, "body": ""}),
    ("gmail_create_draft", {**DRAFT, "body": "x" * 20001}),
    ("gmail_create_draft", {**DRAFT, "reply_to_message_id": "../x"}),
    ("gmail_send_draft", {"draft_id": "x" * 257}),
])
def test_malformed_input_is_rejected_by_schema(google_backend, name, args):
    g = google_backend
    result = g.call(name, **args)
    assert result["isError"]
    assert result["content"][0]["text"].startswith("bad_argument:")
    assert g.calls == []


@pytest.mark.parametrize("approved", ["bad", "2030-01-01", "2030-01-01T00:00:00"])
def test_malformed_approval_is_bad_argument(google_backend, approved):
    g = google_backend
    result = g.call("gmail_send_draft", draft_id="draft1", approved_at=approved)
    assert result["content"][0]["text"].startswith("bad_argument:")
    assert g.calls == []


@pytest.mark.parametrize("change", [{"subject": "Hello\nBcc: victim@example.org"}, {"to": ["a@example.org\nBcc: victim@example.org"]}])
def test_header_injection_is_bad_argument(google_backend, change):
    g = google_backend
    result = g.call("gmail_create_draft", **{**DRAFT, **change})
    assert result["content"][0]["text"].startswith("bad_argument:")
    assert g.calls == []
