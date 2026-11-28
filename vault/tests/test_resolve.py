import json
import os
import re

import pytest
from conftest import app_headers, put_row
from psycopg import connect

from app.access import close_browse, open_browse

_URL = "/vault/v1/resolve"
_PORTAL = "https://portal.korea.ac.kr"
_SHOP = "https://shop.example.test"
_LOGIN = {"username": "id-0001", "password": "pw-0001"}
_CARD = {
    "card_number": "4111111111111234",
    "card_expiry": "08/29",
    "card_cvc": "731",
    "card_holder": "카드 시험 사용자",
}
_SEED = "JBSWY3DPEHPK3PXP"


@pytest.fixture
def grant():
    numbers = []

    def open_for(placeholders, user_id="u_1"):
        number = open_browse(user_id, placeholders)
        numbers.append(number)
        return number

    yield open_for
    for number in numbers:
        close_browse(number)


def _placeholders(ref, *fields):
    return [f"{{{{vault:{ref}.{field}}}}}" for field in fields]


def _resolve(client, placeholders, origin=_PORTAL, user_id="u_1"):
    return client.post(
        _URL,
        headers=app_headers(user_id),
        json={"origin": origin, "placeholders": placeholders},
    )


def _assert_error(response, status, code):
    assert response.status_code == status
    assert set(response.json()) == {"detail"}
    assert response.json()["detail"].startswith(f"{code}: ")


def test_t20_login_otp_duplicate_and_default_port(client, grant):
    ref = put_row("u_1", "login", _PORTAL, "포털 로그인", _LOGIN | {"totp_seed": _SEED})
    username, password, otp = _placeholders(ref, *_LOGIN, "totp")
    placeholders = [username, password, otp, password]
    grant(placeholders)
    response = client.post(
        _URL,
        headers=app_headers("u_1") | {"Content-Type": "text/plain"},
        content=json.dumps({"origin": _PORTAL + ":443", "placeholders": placeholders}),
    )
    assert response.status_code == 200
    assert set(response.json()) == {"values"}
    values = response.json()["values"]
    assert list(values) == [username, password, otp]
    assert values[username] == _LOGIN["username"]
    assert values[password] == _LOGIN["password"]
    assert re.fullmatch(r"[0-9]{6}", values[otp])
    assert _SEED not in response.text


def test_t20_all_card_fields(client, grant):
    ref = put_row("u_1", "card", _SHOP, "시험용 카드", _CARD)
    placeholders = _placeholders(ref, *_CARD)
    grant(placeholders)
    response = _resolve(client, placeholders, _SHOP)
    assert response.status_code == 200
    assert response.json() == {
        "values": dict(zip(placeholders, _CARD.values(), strict=True))
    }


def test_t21_site_mismatch_is_all_or_nothing(client, grant):
    portal = put_row("u_1", "login", _PORTAL, "포털", _LOGIN)
    other = put_row("u_1", "login", _SHOP, "쇼핑몰", _LOGIN)
    placeholders = _placeholders(portal, "username") + _placeholders(other, "password")
    grant(placeholders)
    for selected, origin in (
        (placeholders, _PORTAL),
        (placeholders[:1], _PORTAL.replace("https", "http")),
    ):
        response = _resolve(client, selected, origin)
        _assert_error(response, 403, "site_mismatch")
        assert all(value not in response.text for value in _LOGIN.values())


def test_t22_unknown_item_checks_the_entire_list_first(client, grant):
    other_user = put_row("u_2", "login", _PORTAL, "다른 유저의 포털", _LOGIN)
    other_site = put_row("u_1", "login", _SHOP, "다른 사이트", _LOGIN)
    mismatch = _placeholders(other_site, "password")
    for ref in ("v_123456789", other_user):
        unknown = _placeholders(ref, "password")
        grant(mismatch + unknown)
        response = _resolve(client, mismatch + unknown)
        _assert_error(response, 404, "unknown_item")
        assert unknown[0] in response.json()["detail"]
        assert mismatch[0] not in response.json()["detail"]


def test_t22_missing_field(client, grant):
    ref = put_row("u_1", "login", _PORTAL, "OTP 없는 포털", _LOGIN)
    placeholders = _placeholders(ref, "password", "totp")
    grant(placeholders)
    response = _resolve(client, placeholders)
    _assert_error(response, 404, "no_value")
    assert placeholders[1] in response.json()["detail"]
    assert _LOGIN["password"] not in response.text


def test_t22_authentication_precedes_body(client, backend):
    response = client.post(
        _URL, headers={"Content-Type": "application/json"}, content=b"{"
    )
    _assert_error(response, 401, "unauthorized")
    assert not backend.requests


def test_t22_corrupted_ciphertext(client, grant):
    ref = put_row("u_1", "login", _PORTAL, "포털", _LOGIN)
    item_id = int(ref[2:])
    with connect(os.environ["DATABASE_URL"]) as conn:
        sealed = bytearray(
            conn.execute(
                "SELECT sealed FROM vault.items WHERE id = %s", (item_id,)
            ).fetchone()[0]
        )
        sealed[19] ^= 1
        conn.execute(
            "UPDATE vault.items SET sealed = %s WHERE id = %s", (bytes(sealed), item_id)
        )
    placeholders = _placeholders(ref, "password")
    grant(placeholders)
    response = _resolve(client, placeholders)
    _assert_error(response, 500, "internal")
    assert ref in response.json()["detail"]
    assert _LOGIN["password"] not in response.text


@pytest.mark.parametrize(
    ("origin", "placeholders"),
    [
        (_PORTAL, ["{{vault:12.password}}"]),
        (_PORTAL, ["{{vault:v_12.pin}}"]),
        (_PORTAL, ["{{vault:v_12.totp_seed}}"]),
        (_PORTAL, [" {{vault:v_12.password}} "]),
        (_PORTAL, ["{{vault:v_007.password}}"]),
        ("https://*.a.com", ["{{vault:v_12.password}}"]),
        ("a.com", ["{{vault:v_12.password}}"]),
        ("https://a\t.com", ["{{vault:v_12.password}}"]),
        (_PORTAL, []),
        (_PORTAL, ["{{vault:v_12.password}}"] * 21),
    ],
)
def test_t23_invalid_origin_or_placeholders(client, grant, origin, placeholders):
    grant(placeholders)
    response = _resolve(client, placeholders, origin)
    _assert_error(response, 422, "bad_argument")
    assert all(placeholder not in response.text for placeholder in placeholders)


@pytest.mark.parametrize(
    "body",
    [b"{", b'{"x":NaN}', b'{"x":Infinity}', b'{"x":-Infinity}', b'"\xff"', b"[]"],
)
def test_t23_invalid_json(client, body):
    response = client.post(
        _URL,
        headers=app_headers("u_1") | {"Content-Type": "application/json"},
        content=body,
    )
    _assert_error(response, 422, "bad_argument")


def test_t24_running_browse_must_belong_to_the_user(client, grant):
    ref = put_row("u_1", "login", _PORTAL, "포털", _LOGIN)
    placeholders = _placeholders(ref, *_LOGIN)

    for other_user_browse_open in (False, True):
        if other_user_browse_open:
            grant(placeholders, "u_2")
        response = _resolve(client, placeholders)
        _assert_error(response, 403, "site_mismatch")
        assert all(value not in response.text for value in _LOGIN.values())

    number = grant(placeholders)
    response = _resolve(client, placeholders)
    assert response.status_code == 200
    assert response.json() == {
        "values": dict(zip(placeholders, _LOGIN.values(), strict=True))
    }
    close_browse(number)
    _assert_error(_resolve(client, placeholders), 403, "site_mismatch")


def test_t35_json_body_limit_in_bytes(client, grant):
    ref = put_row("u_1", "login", _PORTAL, "포털", _LOGIN)
    placeholders = _placeholders(ref, "password")
    grant(placeholders)
    body = json.dumps(
        {"origin": _PORTAL, "placeholders": placeholders, "extra": "한"},
        ensure_ascii=False,
    )
    content = body.encode().ljust(65_536)
    headers = app_headers("u_1") | {"Content-Type": "application/json"}
    response = client.post(_URL, headers=headers, content=content)
    assert response.status_code == 200
    assert response.json() == {"values": {placeholders[0]: _LOGIN["password"]}}
    _assert_error(
        client.post(_URL, headers=headers, content=content + b" "), 422, "bad_argument"
    )


def test_login_payment_password_resolves_for_its_site(client, grant):
    ref = put_row("u_1", "login", _SHOP, "쇼핑 로그인", _LOGIN | {"payment_password": "246810"})
    placeholders = _placeholders(ref, "username", "payment_password")
    grant(placeholders)
    response = _resolve(client, placeholders, origin=_SHOP)
    assert response.status_code == 200
    assert response.json()["values"][placeholders[1]] == "246810"
