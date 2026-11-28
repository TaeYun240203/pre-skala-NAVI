import json
import os
import re
from dataclasses import replace

import httpx
import pytest
from conftest import TEST_KEY, app_headers
from psycopg import connect
from psycopg.rows import dict_row

from app import state
from app.config import load_settings
from app.secret import unseal

_ITEMS = "/vault/v1/items"
_LOGIN = {
    "site": "https://portal.korea.ac.kr",
    "kind": "login",
    "label": "학교 계정",
    "values": {"username": "id-0001", "password": "pw-0001"},
}
_CARD = {
    "site": _LOGIN["site"],
    "kind": "card",
    "label": "시험 카드",
    "values": {
        "card_cvc": "731",
        "card_number": "4111111111111234",
        "card_expiry": "08/29",
    },
}
_SEED = "JBSWY3DPEHPK3PXP===="
_PRIVATE_MARKER = "vault-input-marker"
_PUBLIC_FIELDS = ["id", "site", "kind", "label", "fields", "hint", "updated_at"]


def _assert_error(response, status, code):
    assert response.status_code == status
    error = response.json()
    assert list(error) == ["detail"]
    assert error["detail"].startswith(f"{code}: ")


def _put(client, body=_LOGIN, user_id="u_1"):
    response = client.put(_ITEMS, headers=app_headers(user_id), json=body)
    assert response.status_code == 200
    return response.json()


def _list(client, user_id="u_1"):
    response = client.get(_ITEMS, headers=app_headers(user_id))
    assert response.status_code == 200
    assert list(response.json()) == ["items"]
    return response.json()["items"]


@pytest.mark.parametrize("user_id", [None, "", " \t "])
def test_t8_user_header_precedes_authentication_and_body(client, backend, user_id):
    headers = {"Content-Type": "application/json"}
    if user_id is not None:
        headers["X-User-Id"] = user_id
    _assert_error(client.get(_ITEMS, headers=headers), 400, "missing_user")
    _assert_error(
        client.put(_ITEMS, headers=headers, content=b"{"), 400, "missing_user"
    )
    assert not backend.requests


@pytest.mark.parametrize(
    "authorization", [None, "bearer token-u1", "Bearer", "Basic x"]
)
def test_t9_bad_authorization_format_skips_backend(client, backend, authorization):
    headers = {"X-User-Id": "u_1", "Content-Type": "application/json"}
    if authorization is not None:
        headers["Authorization"] = authorization
    _assert_error(
        client.put(_ITEMS, headers=headers, content=b"{"), 401, "unauthorized"
    )
    assert not backend.requests


def test_t9_backend_authentication_precedes_body_and_ignores_app_token(client, backend):
    headers = app_headers("u_1") | {"Content-Type": "application/json"}
    assert client.get(_ITEMS, headers=headers).status_code == 200
    headers["X-App-Token"] = "ignored"
    assert client.get(_ITEMS, headers=headers).status_code == 200
    headers["Authorization"] = "Bearer invalid"
    _assert_error(
        client.put(_ITEMS, headers=headers, content=b"{"), 401, "unauthorized"
    )
    assert [request.url.path for request in backend.requests] == ["/api/me"] * 3
    assert backend.requests[-1].headers["Authorization"] == "Bearer invalid"


@pytest.mark.parametrize("app_token", [None, "", "wrong"])
def test_t9_configured_app_token_is_required(client, backend, monkeypatch, app_token):
    monkeypatch.setattr(state, "settings", replace(state.settings, app_token="team"))
    headers = app_headers("u_1")
    if app_token is not None:
        headers["X-App-Token"] = app_token
    _assert_error(client.get(_ITEMS, headers=headers), 401, "bad_app_token")
    assert not backend.requests
    headers["X-App-Token"] = "team"
    assert client.get(_ITEMS, headers=headers).status_code == 200


def test_backend_url_defaults_to_account_service(monkeypatch):
    monkeypatch.delenv("BACKEND_URL")
    assert load_settings().backend_url == "http://account"


@pytest.mark.parametrize(
    "status, body",
    [
        (401, {"detail": _PRIVATE_MARKER}),
        (500, {"detail": _PRIVATE_MARKER}),
        (200, b""),
        (200, b"{"),
        (200, None),
        (200, []),
        (200, {}),
        (200, {"user_id": 1}),
        (200, {"user_id": ""}),
        (200, {"user_id": "  "}),
    ],
)
def test_t10_backend_responses(client, backend, status, body):
    backend.reply(status, body)
    response = client.get(_ITEMS, headers=app_headers("u_1"))
    if status == 401:
        _assert_error(response, 401, "unauthorized")
    else:
        _assert_error(response, 503, "backend_unavailable")
    assert _PRIVATE_MARKER not in response.text


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.ConnectError])
def test_t10_backend_transport_failures(client, backend, error):
    backend.fail(error(_PRIVATE_MARKER))
    response = client.get(_ITEMS, headers=app_headers("u_1"))
    _assert_error(response, 503, "backend_unavailable")
    assert _PRIVATE_MARKER not in response.text


def test_t11_user_mismatch(client):
    headers = app_headers("u_1") | {"X-User-Id": "u_2"}
    _assert_error(client.get(_ITEMS, headers=headers), 401, "user_mismatch")


@pytest.mark.parametrize("content_type", ["application/json", "text/plain"])
def test_t12_login_public_fields_only(client, content_type):
    body = json.dumps(_LOGIN)
    if content_type == "text/plain":
        body = body[:-1] + ', "unused": ' + "9" * 5000 + "}"
    response = client.put(
        _ITEMS,
        content=body.encode("utf-8"),
        headers=app_headers("u_1") | {"Content-Type": content_type},
    )
    assert response.status_code == 200
    item = response.json()
    assert list(item) == _PUBLIC_FIELDS
    assert item["id"].startswith("v_")
    assert item["site"] == _LOGIN["site"]
    assert item["kind"] == _LOGIN["kind"]
    assert item["label"] == _LOGIN["label"]
    assert item["fields"] == ["username", "password"]
    assert item["hint"] is None
    assert all(value not in response.text for value in _LOGIN["values"].values())


def test_t13_database_row_has_no_plaintext_values(client):
    item = _put(client)
    with connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        row = conn.execute(
            "SELECT * FROM vault.items WHERE user_id = %s AND id = %s",
            ("u_1", int(item["id"][2:])),
        ).fetchone()
    assert row is not None
    for value in row.values():
        raw = value if isinstance(value, bytes) else str(value).encode("utf-8")
        assert b"id-0001" not in raw
        assert b"pw-0001" not in raw
    assert (
        unseal(TEST_KEY, "u_1", _LOGIN["kind"], _LOGIN["site"], row["sealed"])
        == (_LOGIN["values"])
    )


def test_t14_card_field_order_and_hint(client):
    item = _put(client, _CARD)
    assert list(item) == _PUBLIC_FIELDS
    assert item["fields"] == ["card_number", "card_expiry", "card_cvc"]
    assert item["hint"] == "1234"
    assert re.fullmatch(r"v_[1-9][0-9]{0,17}", item["id"])
    assert re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}\+09:00",
        item["updated_at"],
    )
    metadata = {
        key: value for key, value in item.items() if key not in {"id", "updated_at"}
    }
    for value in _CARD["values"].values():
        assert value not in json.dumps(metadata)


def test_t15_put_replaces_only_same_site_and_kind(client):
    original = _put(
        client, _LOGIN | {"values": _LOGIN["values"] | {"totp_seed": _SEED}}
    )
    assert original["fields"] == ["username", "password", "totp_seed"]
    replacement = _put(
        client,
        _LOGIN
        | {
            "label": "변경된 계정",
            "values": _LOGIN["values"] | {"password": "pw-0002"},
        },
    )
    assert replacement["id"] == original["id"]
    assert replacement["label"] == "변경된 계정"
    assert replacement["fields"] == ["username", "password"]
    assert _list(client) == [replacement]
    card = _put(client, _CARD)
    assert card["id"] != replacement["id"]
    assert _list(client) == [card, replacement]


def test_t16_list_put_order_and_id_tiebreaker(client):
    first = _put(client)
    second = _put(client, _LOGIN | {"site": "https://example.test"})
    assert _list(client) == [second, first]
    updated = _put(client)
    assert _list(client) == [updated, second]
    with connect(os.environ["DATABASE_URL"]) as conn:
        conn.execute(
            "UPDATE vault.items SET updated_at = now() WHERE user_id = %s", ("u_1",)
        )
    assert [item["id"] for item in _list(client)] == [second["id"], first["id"]]


def test_t17_delete(client):
    item = _put(client)
    path = f"{_ITEMS}/{item['id']}"
    headers = app_headers("u_1")
    response = client.delete(path, headers=headers)
    assert response.status_code == 204
    assert response.content == b""
    _assert_error(client.delete(path, headers=headers), 404, "not_found")
    assert _list(client) == []


@pytest.mark.parametrize(
    "item_id", ["v_abc", "12", "v_007", "v_99999999999999999999", "v_１"]
)
def test_t17_delete_invalid_item_id(client, item_id):
    response = client.delete(f"{_ITEMS}/{item_id}", headers=app_headers("u_1"))
    _assert_error(response, 404, "not_found")


def test_t18_items_are_isolated_by_user(client):
    first = _put(client)
    assert _list(client, "u_2") == []
    response = client.delete(f"{_ITEMS}/{first['id']}", headers=app_headers("u_2"))
    _assert_error(response, 404, "not_found")
    second = _put(client, _LOGIN, "u_2")
    assert second["id"] != first["id"]
    assert _list(client) == [first]
    assert _list(client, "u_2") == [second]


@pytest.mark.parametrize(
    "field, value, code",
    [
        ("site", None, "bad_site"),
        ("site", 1, "bad_site"),
        ("site", "https://example.test/" + _PRIVATE_MARKER, "bad_site"),
        ("site", "https://example\0.test", "bad_site"),
        ("site", "https://example\ud800.test", "bad_site"),
        ("kind", None, "bad_kind"),
        ("kind", [], "bad_kind"),
        ("kind", _PRIVATE_MARKER, "bad_kind"),
        ("label", None, "bad_label"),
        ("label", 1, "bad_label"),
        ("label", "", "bad_label"),
        ("label", _PRIVATE_MARKER.ljust(41, "x"), "bad_label"),
        ("label", "name\0", "bad_label"),
        ("label", "name\udfff", "bad_label"),
        ("values", None, "bad_values"),
        ("values", [], "bad_values"),
        ("values", {"password": "pw-0001"}, "bad_values"),
        ("values", _LOGIN["values"] | {"unknown": _PRIVATE_MARKER}, "bad_values"),
        ("values", _LOGIN["values"] | {"card_number": "1234"}, "bad_values"),
        ("values", _LOGIN["values"] | {"password": True}, "bad_values"),
    ],
)
def test_t19_invalid_top_level_fields(client, field, value, code):
    body = _LOGIN | {field: value}
    if value is None:
        del body[field]
    response = client.put(
        _ITEMS,
        headers=app_headers("u_1") | {"Content-Type": "application/json"},
        content=json.dumps(body).encode("utf-8"),
    )
    _assert_error(response, 422, code)
    assert _PRIVATE_MARKER not in response.text


@pytest.mark.parametrize(
    "field, value, code",
    [
        ("card_number", "1" * 11, "bad_card_number"),
        ("card_number", "1" * 20, "bad_card_number"),
        ("card_number", "４" * 12, "bad_card_number"),
        ("card_expiry", "00/29", "bad_card_expiry"),
        ("card_expiry", "13/29", "bad_card_expiry"),
        ("card_expiry", "8/29", "bad_card_expiry"),
        ("card_expiry", "08/２９", "bad_card_expiry"),
        ("card_cvc", "12", "bad_card_cvc"),
        ("card_cvc", "12345", "bad_card_cvc"),
        ("card_cvc", "７３１", "bad_card_cvc"),
        ("totp_seed", "abc=", "bad_totp_seed"),
        ("totp_seed", "A" * 257, "bad_totp_seed"),
        ("totp_seed", "ABCDEF", "bad_totp_seed"),
        ("username", "", "bad_value"),
        ("username", "name\0", "bad_value"),
        ("username", "name\ud800", "bad_value"),
        ("password", _PRIVATE_MARKER.ljust(257, "x"), "bad_value"),
        ("password", "pw\0", "bad_value"),
        ("password", "pw\udfff", "bad_value"),
        ("card_holder", "", "bad_value"),
        ("card_holder", "name\0", "bad_value"),
        ("card_holder", "name\ud800", "bad_value"),
        ("payment_password", "", "bad_payment_password"),
        ("payment_password", "1" * 65, "bad_payment_password"),
        ("payment_password", "12\0", "bad_payment_password"),
    ],
)
def test_t19_invalid_values(client, field, value, code):
    item = _CARD if field.startswith("card_") else _LOGIN
    body = item | {"values": item["values"] | {field: value}}
    response = client.put(
        _ITEMS,
        headers=app_headers("u_1") | {"Content-Type": "application/json"},
        content=json.dumps(body).encode("utf-8"),
    )
    _assert_error(response, 422, code)
    assert _PRIVATE_MARKER not in response.text


@pytest.mark.parametrize(
    "content",
    [
        b'{"value":"vault-input-marker",',
        b'{"value":"\xff"}',
        b"null",
        b"[]",
        b'{"unused":NaN}',
        b'{"unused":Infinity}',
        b'{"unused":-Infinity}',
        b'{"unused":' + b"[" * 6000 + b"0" + b"]" * 5999 + b"}",
    ],
)
def test_t19_invalid_json_body(client, content):
    response = client.put(
        _ITEMS,
        headers=app_headers("u_1") | {"Content-Type": "application/json"},
        content=content,
    )
    _assert_error(response, 422, "bad_body")
    assert _PRIVATE_MARKER not in response.text


def test_t34_body_size_boundary(client):
    headers = app_headers("u_1") | {"Content-Type": "application/json"}
    body = json.dumps(_LOGIN).encode("utf-8").ljust(65_536, b" ")
    assert client.put(_ITEMS, headers=headers, content=body).status_code == 200
    response = client.put(_ITEMS, headers=headers, content=body + b" ")
    _assert_error(response, 422, "bad_body")


def test_login_payment_password_is_optional_field(client):
    saved = _put(client, _LOGIN | {"values": _LOGIN["values"] | {"payment_password": "123456"}})
    assert saved["fields"] == ["username", "password", "payment_password"]
    assert "123456" not in json.dumps(_list(client))


def test_card_rejects_payment_password(client):
    body = _CARD | {"values": _CARD["values"] | {"payment_password": "123456"}}
    response = client.put(
        _ITEMS,
        headers=app_headers("u_1") | {"Content-Type": "application/json"},
        content=json.dumps(body).encode("utf-8"),
    )
    _assert_error(response, 422, "bad_values")
