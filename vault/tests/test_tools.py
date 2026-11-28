import json
from dataclasses import replace

import httpx
import pytest
from conftest import INTERNAL_TOKEN, mcp_call, mcp_request, mcp_tools, put_row
from fastapi import FastAPI, Request

from app import state
from app.access import running_browses

_PORTAL = "https://portal.korea.ac.kr"
_LOGIN = {"username": "id-0001", "password": "pw-0001"}
_CARD = {"card_number": "4111111111111234", "card_expiry": "08/29", "card_cvc": "731"}
_ARGS = {"task": "등록된 주문 확인", "site": _PORTAL}


def _placeholders(ref, *fields):
    return {field: f"{{{{vault:{ref}.{field}}}}}" for field in fields}


def _text(result, error=False):
    assert result["isError"] is error
    assert "structuredContent" not in result
    assert len(result["content"]) == 1
    assert result["content"][0]["type"] == "text"
    return result["content"][0]["text"]


def test_t25_tool_schemas(client):
    tools = {tool["name"]: tool for tool in mcp_tools(client)}
    assert set(tools) == {"vault_sites", "browse", "vault_save_profile", "vault_update_profile"}
    for name in ("vault_save_profile", "vault_update_profile"):
        schema = tools[name]["inputSchema"]
        assert set(schema["properties"]) == {"field", "value"}
        assert set(schema["required"]) == {"field", "value"}
    assert all("outputSchema" not in tool for tool in tools.values())
    assert not tools["vault_sites"]["inputSchema"].get("properties")
    schema = tools["browse"]["inputSchema"]
    assert set(schema["properties"]) == {"task", "site"}
    assert not schema.get("required")


@pytest.mark.parametrize("tool", ["vault_sites", "browse"])
def test_t26_required_user_header(client, tool):
    result = mcp_call(client, None, tool, {})
    assert _text(result, error=True).startswith("missing_user: ")


def test_t27_sites_contain_only_the_users_metadata_and_placeholders(client):
    seed = "JBSWY3DPEHPK3PXP"
    card_site = "https://shop.example.test"
    login = put_row(
        "u_1", "login", _PORTAL, "학교 로그인", _LOGIN | {"totp_seed": seed}
    )
    card = put_row("u_1", "card", card_site, "주문 카드", _CARD)
    put_row("u_2", "login", _PORTAL, "다른 유저의 포털", _LOGIN)
    text = _text(mcp_call(client, "u_1", "vault_sites", {}))
    assert "\n" not in text
    assert "학교 로그인" in text
    assert all(value not in text for value in (*_LOGIN.values(), *_CARD.values(), seed))
    assert json.loads(text) == {
        "items": [
            {
                "id": card,
                "label": "주문 카드",
                "kind": "card",
                "site": card_site,
                "placeholders": _placeholders(card, *_CARD),
            },
            {
                "id": login,
                "label": "학교 로그인",
                "kind": "login",
                "site": _PORTAL,
                "placeholders": _placeholders(login, *_LOGIN, "totp"),
            },
        ],
    }
    assert list(json.loads(text)["items"][1]["placeholders"]) == [*_LOGIN, "totp"]


def test_t28_browse_passes_exact_arguments_and_scoped_placeholders(client, relay):
    default_site = "https://a.com"
    port_site = "https://a.com:8443"
    login = put_row("u_1", "login", default_site, "로그인", _LOGIN)
    card = put_row("u_1", "card", default_site, "카드", _CARD)
    port_login = put_row("u_1", "login", port_site, "포트 로그인", _LOGIN)
    put_row("u_1", "login", "https://a.com:9443", "다른 포트", _LOGIN)
    put_row("u_2", "login", default_site, "다른 유저", _LOGIN)
    args = {"task": "  장바구니 조회  ", "site": "a.com:8443"}
    expected = [
        *_placeholders(port_login, *_LOGIN).values(),
        *_placeholders(card, *_CARD).values(),
        *_placeholders(login, *_LOGIN).values(),
    ]

    def answer(request):
        assert request.method == "POST"
        assert request.url.path == "/computer/browse"
        assert request.headers["X-User-Id"] == "u_1"
        assert json.loads(request.content) == args | {"placeholders": expected}
        assert list(running_browses.values()) == [("u_1", frozenset(expected))]
        return httpx.Response(200, json={"ok": True, "result": "주문 확인 완료"})

    relay.answer_with(answer)
    assert _text(mcp_call(client, "u_1", "browse", args)) == "주문 확인 완료"
    assert len(relay.requests) == 1
    assert not running_browses


def test_t29_browse_without_matching_items(client, relay):
    put_row("u_1", "login", "https://a.com", "다른 사이트", _LOGIN)

    def answer(request):
        assert json.loads(request.content) == _ARGS | {"placeholders": []}
        assert list(running_browses.values()) == [("u_1", frozenset())]
        return httpx.Response(200, json={"result": ""})

    relay.answer_with(answer)
    assert _text(mcp_call(client, "u_1", "browse", _ARGS)) == ""
    assert not running_browses


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (
            503,
            {"detail": "relay_offline: 아직 연결되지 않았습니다."},
            "not_connected: 아직 연결되지 않았습니다.",
        ),
        (504, {"detail": "마감이 지났습니다."}, "timeout: 마감이 지났습니다."),
        (
            502,
            {"detail": "실행기: 요청: 작업이 실패했습니다."},
            "failed: 요청: 작업이 실패했습니다.",
        ),
        (
            422,
            {"detail": "bad_argument: 인자 형식이 틀렸습니다."},
            "bad_argument: 인자 형식이 틀렸습니다.",
        ),
        (500, {"detail": 123}, "failed: 500"),
        (201, {"result": "미사용"}, "failed: 201"),
        (301, None, "failed: 301"),
        (200, {}, "failed: 200"),
        (200, {"result": 3}, "failed: 200"),
        (200, b"{", "failed: 200"),
    ],
)
def test_t30_relay_response_errors(client, relay, status, body, expected):
    relay.reply(status, body)
    assert _text(mcp_call(client, "u_1", "browse", _ARGS), error=True) == expected
    assert not running_browses


@pytest.mark.parametrize(
    ("error_type", "code"),
    [
        (httpx.ReadTimeout, "timeout"),
        (httpx.ConnectError, "failed"),
        (httpx.ConnectTimeout, "failed"),
    ],
)
def test_t30_relay_transport_errors(client, relay, error_type, code):
    relay.fail(error_type("전송 실패 합성 값"))
    error = _text(mcp_call(client, "u_1", "browse", _ARGS), error=True)
    assert error.startswith(f"{code}: ")
    assert "전송 실패 합성 값" not in error
    assert not running_browses


def test_t30_user_and_arguments_checked_before_relay_configuration(
    client, relay, monkeypatch
):
    monkeypatch.setattr(
        state, "settings", replace(state.settings, computer_browse_url=None)
    )
    for user_id, args, code in (
        (None, {}, "missing_user"),
        ("u_1", {}, "bad_argument"),
        ("u_1", _ARGS | {"task": " "}, "bad_argument"),
        ("u_1", _ARGS | {"site": "https://*.a.com"}, "bad_argument"),
        ("u_1", _ARGS, "internal"),
    ):
        assert _text(mcp_call(client, user_id, "browse", args), error=True).startswith(
            f"{code}: "
        )
    assert not relay.requests
    assert not running_browses


@pytest.mark.parametrize("text", ["  주문 확인 결과\n다음 줄 ", ""])
def test_t31_browse_returns_the_relays_text_unmodified(client, relay, text):
    relay.reply(200, {"ok": True, "result": text})
    assert _text(mcp_call(client, "u_1", "browse", _ARGS)) == text


def test_t32_mcp_is_post_only_and_internal(client):
    response = client.get("/vault/mcp")
    assert response.status_code == 405
    assert not response.content
    headers, body = mcp_request("vault_sites", {}, "u_1")
    response = client.post(
        "/vault/mcp", headers=headers | {"X-Amz-Cf-Id": "edge"}, json=body
    )
    assert response.status_code == 404
    assert not response.content


def _post_mcp(client, headers):
    request_headers, body = mcp_request("vault_sites", {}, "u_1")
    request_headers.pop("X-Internal-Token")
    if isinstance(headers, list):
        request_headers = list(request_headers.items()) + headers
    else:
        request_headers |= headers
    return client.post(
        "/vault/mcp", headers=request_headers, content=json.dumps(body).encode()
    )


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Internal-Token": ""},
        {"X-Internal-Token": "wrong-token"},
        {"X-Internal-Token": INTERNAL_TOKEN + "x"},
        [("X-Internal-Token", INTERNAL_TOKEN), ("X-Internal-Token", INTERNAL_TOKEN)],
        [("X-Internal-Token", INTERNAL_TOKEN), ("X-Internal-Token", "wrong-token")],
    ],
)
def test_mcp_rejects_missing_token(client, relay, headers):
    put_row("u_1", "login", _PORTAL, "학교 로그인", _LOGIN)
    response = _post_mcp(client, headers)
    assert response.status_code == 401
    assert response.json() == {"detail": "internal_token_required"}
    assert not relay.requests


def test_mcp_rejects_when_unconfigured(client, monkeypatch):
    monkeypatch.setattr(state, "settings", replace(state.settings, internal_token=None))
    for headers in ({}, {"X-Internal-Token": INTERNAL_TOKEN}):
        response = _post_mcp(client, headers)
        assert response.status_code == 401
        assert response.json() == {"detail": "internal_token_required"}


def test_mcp_accepts_internal_token(client):
    response = _post_mcp(client, {"X-Internal-Token": INTERNAL_TOKEN})
    assert response.status_code == 200
    assert _text(response.json()["result"]) == json.dumps({"items": []})


def test_browse_sends_internal_token(client, monkeypatch):
    received = []
    fake_relay = FastAPI()

    @fake_relay.post("/computer/browse")
    async def browse(request: Request):
        received.append(request.headers.getlist("x-internal-token"))
        return {"ok": True, "result": "중계 결과"}

    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=fake_relay))
    monkeypatch.setattr(state, "http", http)
    try:
        assert _text(mcp_call(client, "u_1", "browse", _ARGS)) == "중계 결과"
    finally:
        client.portal.call(http.aclose)
    assert received == [[INTERNAL_TOKEN]]
