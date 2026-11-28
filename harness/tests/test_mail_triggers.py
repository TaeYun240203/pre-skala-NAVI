import json

import pytest

from harness.domain import TRIGGER_BODY, MailTrigger
from test_triggers_api import PATH, USER, assert_error, count_triggers, harness, stored

MAIL = {
    "type": "mail", "message_id": "1a22327cec553e3c", "thread_id": "1a22327c5cf73f09",
    "from": "Sender <sender@example.test>", "subject": "Please confirm", "snippet": "Can you reply today?",
    "received_at": "2026-11-29T02:15:41.000+09:00",
}


async def test_mail_trigger_is_stored_before_enqueue(harness, pool):
    # Given the real trigger route and a complete mail body.
    client, enqueue, _ = harness
    # When the account service posts the mail.
    response = await client.post(PATH, headers=USER, json=MAIL)
    # Then the durable row and queued trigger have the mail's dedupe key.
    assert response.status_code == 202
    assert response.json()["duplicate"] is False
    trigger_id = response.json()["trigger_id"]
    row = await stored(pool, trigger_id)
    assert (row["user_id"], row["type"], row["source_key"]) == ("u_1", "mail", MAIL["message_id"])
    assert json.loads(row["body"]) == MAIL
    assert enqueue.calls == [("u_1", trigger_id, True)]


async def test_mail_duplicate_keeps_first_body_and_id(harness, pool):
    # Given an already admitted mail.
    client, _, _ = harness
    first = await client.post(PATH, headers=USER, json=MAIL)
    assert first.status_code == 202
    # When its contents change but the message ID stays the same.
    response = await client.post(PATH, headers=USER, json={**MAIL, "subject": "Changed", "thread_id": None})
    # Then it is the same durable trigger, not another message or turn.
    assert response.status_code == 200
    assert response.json() == {"trigger_id": first.json()["trigger_id"], "duplicate": True}
    assert await count_triggers(pool) == 1
    assert json.loads((await stored(pool, first.json()["trigger_id"]))["body"]) == MAIL


@pytest.mark.parametrize("fields", [
    {"message_id": ""}, {"message_id": "a/b"}, {"message_id": "a\n"}, {"message_id": "a" * 129},
    {"message_id": 123}, {"message_id": None}, {"message_id": "한글"},
    {"thread_id": ""}, {"thread_id": "x/y"}, {"thread_id": "x" * 129}, {"thread_id": 123},
    {"subject": "s" * 301}, {"subject": None}, {"from": "f" * 321}, {"from": 123},
    {"snippet": "s" * 501}, {"snippet": None}, {"snippet": "nul\u0000"},
    {"received_at": "2026-11-29T02:15:41"}, {"received_at": "yesterday"}, {"received_at": 123},
])
async def test_malformed_mail_is_rejected_without_enqueue(harness, pool, fields):
    # Given a malformed mail field at the HTTP boundary.
    client, enqueue, _ = harness
    # When the payload is posted.
    response = await client.post(PATH, headers=USER, json={**MAIL, **fields})
    # Then validation rejects it before storage and queue admission.
    assert_error(response, 422)
    assert await count_triggers(pool) == 0
    assert enqueue.calls == []


@pytest.mark.parametrize("field", ["message_id", "received_at"])
async def test_mail_required_fields_cannot_be_omitted(harness, field):
    # Given a payload missing one required field.
    client, enqueue, _ = harness
    payload = {key: value for key, value in MAIL.items() if key != field}
    # When it is posted.
    response = await client.post(PATH, headers=USER, json=payload)
    # Then the route returns the existing validation error.
    assert_error(response, 422)
    assert enqueue.calls == []


@pytest.mark.parametrize("optional", [
    {}, {"thread_id": None},
    {"thread_id": "T_-" + "0" * 125, "from": "f" * 320, "subject": "s" * 300, "snippet": "s" * 500},
])
async def test_mail_defaults_and_exact_limits_are_accepted(harness, optional):
    # Given only required fields, or optional fields at their exact limits.
    client, _, _ = harness
    payload = {"type": "mail", "message_id": "M_-" + "0" * 125, "received_at": MAIL["received_at"], **optional}
    # When the route admits the mail and the queue parses its body.
    response = await client.post(PATH, headers=USER, json=payload)
    body = TRIGGER_BODY.validate_json(json.dumps(payload))
    # Then empty defaults and nullable thread IDs preserve the contract.
    assert response.status_code == 202
    assert isinstance(body, MailTrigger)
    assert (body.sender, body.subject, body.snippet, body.thread_id) == (
        optional.get("from", ""), optional.get("subject", ""), optional.get("snippet", ""), optional.get("thread_id"),
    )
