import base64
from datetime import UTC, datetime
from email import policy
from email.parser import BytesParser

import pytest
import sqlalchemy as sa

from conftest import google_reply
from service.storage import google_writes

DRAFT = {"to": ["recipient@example.org"], "cc": ["copy@example.org"], "subject": "Hello", "body": "Message body"}
CREATED = datetime(2030, 1, 1, tzinfo=UTC)
APPROVED = "2030-01-02T00:00:00Z"


def create_draft(g, **changes):
    result = g.call("gmail_create_draft", **{**DRAFT, **changes})["structuredContent"]
    with g.store.engine.begin() as conn:
        conn.execute(google_writes.update().values(created_at=CREATED))
    return result


def draft_provider(method, url, **kwargs):
    assert method == "POST" and url.endswith("/drafts")
    return google_reply({"id": "draft1", "message": {"threadId": "thread1"}})


def test_gmail_readonly_grant_reads_but_cannot_write(google_backend):
    g = google_backend
    g.scope = "https://www.googleapis.com/auth/gmail.readonly"
    g.handler = lambda *a, **kw: google_reply({"messages": []})
    assert g.call("gmail_search")["structuredContent"] == {"messages": []}
    result = g.call("gmail_create_draft", **DRAFT)
    assert result["content"][0]["text"].startswith("reconnect_required:")
    assert "gmail" in g.store.grant_map(g.owner)


@pytest.mark.parametrize("key", [None, "draft-key"])
def test_draft_records_owned_result_and_mime(google_backend, key):
    g = google_backend
    g.handler = draft_provider
    result = create_draft(g, dedupe_key=key)
    assert result == {
        "draft_id": "draft1", "to": DRAFT["to"], "cc": DRAFT["cc"],
        "subject": "Hello", "thread_id": "thread1", "duplicate": False,
    }
    raw = g.calls[0][2]["json"]["message"]["raw"]
    email = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw))
    assert str(email["To"]) == DRAFT["to"][0]
    assert str(email["Cc"]) == DRAFT["cc"][0]
    assert email.get_content().strip() == DRAFT["body"]
    with g.store.engine.connect() as conn:
        row = conn.execute(google_writes.select()).mappings().one()
    assert row["dedupe_key"] == (key or "draft:draft1")
    assert row["kind"] == "draft" and row["owner"] == g.owner


def test_draft_replay_skips_google_including_refresh(google_backend):
    g = google_backend
    g.handler = draft_provider
    first = create_draft(g, dedupe_key="draft-key")
    g.scope = ""
    result = g.call("gmail_create_draft", **DRAFT, dedupe_key="draft-key")
    assert result["structuredContent"] == {**first, "duplicate": True}
    assert len(g.calls) == 1


def test_reply_draft_sets_thread_and_headers(google_backend):
    g = google_backend

    def provider(method, url, **kwargs):
        if method == "GET":
            assert url.endswith("/messages/original")
            return google_reply({"threadId": "original-thread", "payload": {"headers": [
                {"name": "Message-ID", "value": "<original@example.org>"},
                {"name": "References", "value": "<ancestor@example.org>"},
                {"name": "Subject", "value": "Original subject"},
            ]}})
        assert kwargs["json"]["message"]["threadId"] == "original-thread"
        raw = kwargs["json"]["message"]["raw"]
        email = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw))
        assert str(email["In-Reply-To"]) == "<original@example.org>"
        assert str(email["References"]) == "<ancestor@example.org> <original@example.org>"
        assert str(email["Subject"]) == "Re: Original subject"
        return google_reply({"id": "draft1", "message": {"threadId": "original-thread"}})

    g.handler = provider
    result = create_draft(g, subject="", reply_to_message_id="original")
    assert result["thread_id"] == "original-thread"
    assert result["subject"] == "Re: Original subject"


def test_send_without_approval_never_calls_google(google_backend):
    g = google_backend
    result = g.call("gmail_send_draft", draft_id="unknown")
    assert result["content"][0]["text"].startswith("needs_approval:")
    assert g.calls == []


@pytest.mark.parametrize("approved_at", ["2029-12-31T00:00:00Z", CREATED.isoformat()])
def test_send_rejects_draft_at_or_after_approval(google_backend, approved_at):
    g = google_backend
    g.handler = draft_provider
    create_draft(g)
    result = g.call("gmail_send_draft", draft_id="draft1", approved_at=approved_at)
    assert result["content"][0]["text"].startswith("needs_approval:")
    assert len(g.calls) == 1


def test_foreign_draft_is_not_owned(google_backend):
    g = google_backend
    g.handler = draft_provider
    create_draft(g)
    other = g.client.post("/api/auth/dev", json={"name": "Other"}).json()["user"]["user_id"]
    g.headers["X-User-Id"] = other
    result = g.call("gmail_send_draft", draft_id="draft1", approved_at=APPROVED)
    assert result["content"][0]["text"].startswith("not_owned:")
    assert len(g.calls) == 1


@pytest.mark.parametrize("retry_key", ["send-key", "other-key", None])
def test_send_replay_calls_google_once(google_backend, retry_key):
    g = google_backend
    g.handler = draft_provider
    create_draft(g)

    def provider(method, url, **kwargs):
        assert method == "POST" and url.endswith("/drafts/send")
        assert kwargs["json"] == {"id": "draft1"}
        return google_reply({"id": "sent1", "threadId": "thread1"})

    g.handler = provider
    first = g.call("gmail_send_draft", draft_id="draft1", approved_at=APPROVED, dedupe_key="send-key")["structuredContent"]
    g.scope = ""
    second = g.call("gmail_send_draft", draft_id="draft1", approved_at=APPROVED, dedupe_key=retry_key)["structuredContent"]
    assert first == {"message_id": "sent1", "thread_id": "thread1", "draft_id": "draft1", "duplicate": False}
    assert second == {**first, "duplicate": True}
    assert len(g.calls) == 2
    with g.store.engine.connect() as conn:
        assert conn.scalar(sa.select(sa.func.count()).select_from(google_writes).where(google_writes.c.kind == "send")) == 1


def test_refresh_rotation_does_not_deadlock_draft_ledger(google_backend):
    g = google_backend
    g.refresh_token = "rotated-token"
    g.handler = draft_provider
    assert create_draft(g)["draft_id"] == "draft1"
