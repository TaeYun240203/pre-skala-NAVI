import logging

import pytest
import requests
import sqlalchemy as sa

from conftest import google_reply
from service.google_access import GoogleAccess, TOKEN_ENDPOINT
from service.mail_watch import GMAIL, MailWatch
from service.settings import load_local_settings
from service.storage import gmail_cursor, permissions, users
from service.workspace import MAIL


def message(message_id="m1", **fields):
    return {
        "id": message_id, "threadId": "t1", "internalDate": "0",
        "labelIds": ["INBOX", "UNREAD"], "snippet": "Preview",
        "payload": {"headers": [
            {"name": "From", "value": "Sender <sender@example.org>"},
            {"name": "Subject", "value": "Meeting"},
        ]}, **fields,
    }


def cursor(state):
    with state.store.engine.connect() as conn:
        return conn.scalar(sa.select(gmail_cursor.c.history_id).where(
            gmail_cursor.c.owner == state.owner,
        ))


@pytest.fixture
def mailbox(google_backend, monkeypatch):
    state = google_backend
    state.watch = MailWatch(state.store, GoogleAccess(state.store, load_local_settings()), {
        "INTERNAL_TOKEN": "watch-secret", "HARNESS_TRIGGER_URL": "http://harness-test/triggers",
    })
    state.messages = {"m1": message()}
    state.pages = [{"historyId": "200", "history": [
        {"messagesAdded": [{"message": {"id": "m1"}}]},
    ]}]
    state.posts = []
    state.replies = [202]
    state.history_status = 200
    state.profile_id = "100"

    def provider(method, url, **kwargs):
        assert method == "GET"
        assert kwargs["headers"] == {"Authorization": "Bearer private-access-token"}
        if url == f"{GMAIL}/profile":
            return google_reply({"historyId": state.profile_id})
        if url == f"{GMAIL}/history":
            params = kwargs["params"]
            assert params["startHistoryId"] == "100"
            assert params["historyTypes"] == "messageAdded"
            assert params["labelId"] == "INBOX"
            return google_reply(state.pages[int(params.get("pageToken", "0"))], state.history_status)
        assert url.startswith(f"{MAIL}/")
        assert kwargs["params"] == {"format": "metadata", "metadataHeaders": ["From", "Subject"]}
        found = state.messages.get(url.rsplit("/", 1)[1])
        return google_reply(found or {"error": {"code": 404}}, 200 if found else 404)

    def post(url, **kwargs):
        state.posts.append((url, kwargs))
        reply = state.replies.pop(0) if len(state.replies) > 1 else state.replies[0]
        if isinstance(reply, requests.RequestException):
            raise reply
        return google_reply({"duplicate": reply == 200}, reply)

    state.handler = provider
    monkeypatch.setattr("service.mail_watch.requests.post", post)
    with state.store.engine.begin() as conn:
        conn.execute(users.update().where(users.c.id == state.owner).values(email="self@example.org"))
    return state


def test_first_cycle_sets_baseline_without_backlog(mailbox):
    mailbox.watch.cycle()

    assert cursor(mailbox) == "100"
    assert mailbox.posts == []
    assert [url for _, url, _ in mailbox.calls] == [f"{GMAIL}/profile"]


def test_new_unread_inbox_message_posts_exact_contract(mailbox):
    mailbox.watch.save_cursor(mailbox.owner, "100")

    mailbox.watch.cycle()

    assert mailbox.posts == [("http://harness-test/triggers", {
        "json": {"type": "mail", "message_id": "m1", "thread_id": "t1",
                 "from": "Sender <sender@example.org>", "subject": "Meeting", "snippet": "Preview",
                 "received_at": "1970-01-01T09:00:00.000+09:00"},
        "headers": {"X-User-Id": f"u_{mailbox.owner}", "X-Internal-Token": "watch-secret",
                    "Content-Type": "application/json"},
        "timeout": 5, "allow_redirects": False,
    })]
    assert cursor(mailbox) == "200"


@pytest.mark.parametrize("labels", [
    ["INBOX"], ["UNREAD"],
    *[["INBOX", "UNREAD", label] for label in (
        "SENT", "CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_FORUMS", "SPAM", "TRASH",
    )],
])
def test_filtered_labels_are_skipped(mailbox, labels):
    mailbox.watch.save_cursor(mailbox.owner, "100")
    mailbox.messages["m1"]["labelIds"] = labels

    mailbox.watch.cycle()

    assert mailbox.posts == []
    assert cursor(mailbox) == "200"


def test_self_sent_mail_is_skipped_case_insensitively(mailbox):
    mailbox.watch.save_cursor(mailbox.owner, "100")
    mailbox.messages["m1"]["payload"]["headers"][0]["value"] = "Myself <SELF@example.org>"

    mailbox.watch.cycle()

    assert mailbox.posts == []
    assert cursor(mailbox) == "200"


def test_pages_are_deduplicated_and_only_five_newest_are_sent(mailbox):
    mailbox.watch.save_cursor(mailbox.owner, "100")
    mailbox.messages = {f"m{i}": message(f"m{i}", internalDate=str(i * 1000)) for i in range(8)}
    mailbox.pages = [
        {"historyId": "150", "nextPageToken": "1", "history": [{"messagesAdded": [
            {"message": {"id": f"m{i}"}} for i in range(5)
        ]}]},
        {"historyId": "200", "history": [{"messagesAdded": [
            {"message": {"id": f"m{i}"}} for i in range(3, 8)
        ]}]},
    ]

    mailbox.watch.cycle()

    assert [args["json"]["message_id"] for _, args in mailbox.posts] == ["m7", "m6", "m5", "m4", "m3"]
    assert len([url for _, url, _ in mailbox.calls if url.startswith(f"{MAIL}/")]) == 8
    assert cursor(mailbox) == "200"


@pytest.mark.parametrize("failure", [503, requests.ConnectionError("private upstream content")])
def test_post_failure_preserves_cursor_and_retries(mailbox, failure, caplog):
    mailbox.watch.save_cursor(mailbox.owner, "100")
    mailbox.replies = [failure, 200]

    mailbox.watch.cycle()
    assert cursor(mailbox) == "100"
    mailbox.watch.cycle()

    assert len(mailbox.posts) == 2
    assert mailbox.posts[0] == mailbox.posts[1]
    assert cursor(mailbox) == "200"
    assert "private upstream content" not in caplog.text


def test_post_failure_stops_remaining_messages_for_owner(mailbox):
    mailbox.watch.save_cursor(mailbox.owner, "100")
    mailbox.messages["m2"] = message("m2", internalDate="1000")
    mailbox.pages[0]["history"][0]["messagesAdded"].append({"message": {"id": "m2"}})
    mailbox.replies = [503]

    mailbox.watch.cycle()

    assert len(mailbox.posts) == 1
    assert mailbox.posts[0][1]["json"]["message_id"] == "m2"
    assert cursor(mailbox) == "100"


def test_rejected_trigger_does_not_block_later_messages(mailbox):
    mailbox.watch.save_cursor(mailbox.owner, "100")
    mailbox.messages["m2"] = message("m2", internalDate="1000")
    mailbox.pages[0]["history"][0]["messagesAdded"].append({"message": {"id": "m2"}})
    mailbox.replies = [422, 202]

    mailbox.watch.cycle()

    assert len(mailbox.posts) == 2
    assert cursor(mailbox) == "200"


def test_expired_history_resets_without_sending(mailbox):
    mailbox.watch.save_cursor(mailbox.owner, "100")
    mailbox.history_status = 404
    mailbox.profile_id = "300"

    mailbox.watch.cycle()

    assert cursor(mailbox) == "300"
    assert mailbox.posts == []
    assert [url for _, url, _ in mailbox.calls] == [f"{GMAIL}/history", f"{GMAIL}/profile"]


def test_long_mail_fields_are_truncated_without_logging_content(mailbox, caplog):
    mailbox.watch.save_cursor(mailbox.owner, "100")
    mailbox.messages["m1"].update(snippet="s" * 501, payload={"headers": [
        {"name": "fRoM", "value": "f" * 321}, {"name": "SUBJECT", "value": "한" * 301},
    ]})
    caplog.set_level(logging.INFO, logger="service.mail_watch")

    mailbox.watch.cycle()

    body = mailbox.posts[0][1]["json"]
    assert (body["from"], body["subject"], body["snippet"]) == ("f" * 320, "한" * 300, "s" * 500)
    assert all(value not in caplog.text for value in (body["from"], body["subject"], body["snippet"], "watch-secret"))


def test_missing_optional_fields_use_defaults(mailbox):
    mailbox.watch.save_cursor(mailbox.owner, "100")
    mailbox.messages["m1"] = {"id": "m1", "internalDate": "0", "labelIds": ["INBOX", "UNREAD"]}

    mailbox.watch.cycle()

    body = mailbox.posts[0][1]["json"]
    assert (body["from"], body["subject"], body["snippet"], body["thread_id"]) == ("", "", "", None)


@pytest.mark.parametrize("status", [400, 503])
def test_google_failure_skips_owner_without_advancing(mailbox, monkeypatch, status):
    mailbox.watch.save_cursor(mailbox.owner, "100")

    def fail(method, url, **kwargs):
        assert url == TOKEN_ENDPOINT
        return google_reply({"error": "invalid_grant"}, status)

    monkeypatch.setattr("service.google_access.requests.request", fail)
    mailbox.watch.cycle()

    assert cursor(mailbox) == "100"
    assert mailbox.posts == []
    if status == 400:
        assert "gmail" not in mailbox.store.grant_map(mailbox.owner)


def test_cycle_ignores_users_without_gmail_permission(mailbox):
    with mailbox.store.engine.begin() as conn:
        conn.execute(permissions.delete().where(permissions.c.service == "gmail"))

    mailbox.watch.cycle()

    assert cursor(mailbox) is None
    assert mailbox.calls == []
    assert mailbox.posts == []


def test_malformed_message_does_not_stop_next_owner(mailbox, caplog):
    caplog.set_level(logging.WARNING, logger="service.mail_watch")
    second = mailbox.store.sign_in("Second", "google-second", "second@example.org")
    second_owner = int(second["user"]["user_id"][2:])
    credential = mailbox.store.grant_map(mailbox.owner)["gmail"]
    with mailbox.store.engine.begin() as conn:
        conn.execute(permissions.insert().values(
            owner=second_owner, service="gmail", credential=credential,
        ))
    for owner in (mailbox.owner, second_owner):
        mailbox.watch.save_cursor(owner, "100")
    original_handler = mailbox.handler
    fetched = []

    def provider(method, url, **kwargs):
        response = original_handler(method, url, **kwargs)
        if url == f"{MAIL}/m1":
            fetched.append(url)
            if len(fetched) == 1:
                malformed = response.json()
                del malformed["internalDate"]
                return google_reply(malformed)
        return response

    mailbox.handler = provider

    mailbox.watch.cycle()

    assert len(mailbox.posts) == 1
    assert mailbox.posts[0][1]["headers"]["X-User-Id"] == second["user"]["user_id"]
    assert cursor(mailbox) == "100"
    with mailbox.store.engine.connect() as conn:
        assert conn.scalar(sa.select(gmail_cursor.c.history_id).where(
            gmail_cursor.c.owner == second_owner,
        )) == "200"
    warnings = [record for record in caplog.records if record.name == "service.mail_watch"]
    assert [record.args for record in warnings] == [(mailbox.owner, "KeyError")]
    assert all(record.exc_info is None for record in warnings)


def test_message_deleted_before_metadata_read_is_skipped(mailbox):
    mailbox.watch.save_cursor(mailbox.owner, "100")
    mailbox.pages[0]["history"][0]["messagesAdded"].append({"message": {"id": "gone"}})

    mailbox.watch.cycle()

    assert [post[1]["json"]["message_id"] for post in mailbox.posts] == ["m1"]
    assert cursor(mailbox) == "200"


@pytest.mark.parametrize("status", [401, 403, 429])
def test_auth_or_throttle_rejection_keeps_cursor(mailbox, status):
    mailbox.watch.save_cursor(mailbox.owner, "100")
    mailbox.replies = [status, 202]

    mailbox.watch.cycle()
    assert cursor(mailbox) == "100"
    mailbox.watch.cycle()

    assert len(mailbox.posts) == 2
    assert cursor(mailbox) == "200"
