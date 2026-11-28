from dataclasses import replace

from conftest import FakeConn

from app import hub, state

BODY = {"task": "제목 조회", "site": "https://example.test", "placeholders": []}
HEADERS = {"X-User-Id": "u_1"}


def post(client, body=BODY, headers=HEADERS):
    return client.post("/computer/browse", json=body, headers=headers)


def assert_error(response, status, code):
    assert response.status_code == status
    assert response.json()["detail"].startswith(f"{code}: ")


def test_b1_workspace_result(client):
    conn = FakeConn(state.hub, target="workspace")
    conn.answers["browse"] = {"ok": True, "data": {"result": "조회 성공"}}
    assert state.hub.add(conn)
    response = post(client)
    assert response.status_code == 200
    assert response.json() == {"ok": True, "result": "조회 성공"}
    [run] = conn.sent
    assert run["tool"] == "browse" and run["args"] == BODY


def test_b2_requires_workspace(client):
    assert_error(post(client), 503, "not_connected")
    assert state.hub.add(FakeConn(state.hub))
    assert_error(post(client), 503, "not_connected")


def test_b3_bad_request(client):
    for body in (
        {"site": BODY["site"], "placeholders": []},
        {**BODY, "site": ""},
        {**BODY, "placeholders": "text"},
        {"task": BODY["task"], "site": BODY["site"]},
    ):
        assert_error(post(client, body), 422, "bad_argument")
    assert_error(client.post("/computer/browse", content="{", headers=HEADERS), 422, "bad_argument")
    assert_error(post(client, headers={}), 422, "bad_argument")


def test_b4_executor_error_and_timeout(client, monkeypatch):
    conn = FakeConn(state.hub, target="workspace")
    conn.answers["browse"] = {"ok": False, "error": "unsupported", "message": "아직 지원하지 않습니다."}
    assert state.hub.add(conn)
    response = post(client)
    assert_error(response, 502, "failed")
    assert response.json() == {"detail": "failed: 아직 지원하지 않습니다."}
    conn.answers.clear()
    monkeypatch.setattr(hub, "BROWSE_DEADLINE_S", 0.2)
    assert_error(post(client), 504, "timeout")
    assert conn.sent[-1] == {"type": "cancel", "id": conn.sent[-2]["id"]}


def test_b5_cloudfront_is_rejected(client):
    response = post(client, headers={**HEADERS, "X-Amz-Cf-Id": "proxy"})
    assert response.status_code == 404 and not response.content


def test_b6_internal_token_when_configured(client, monkeypatch):
    monkeypatch.setattr(state, "settings", replace(state.settings, internal_token="internal-key"))
    assert post(client).status_code == 401
    assert post(client, headers={**HEADERS, "X-Internal-Token": "other-key"}).status_code == 401
    assert_error(post(client, headers={**HEADERS, "X-Internal-Token": "internal-key"}), 503, "not_connected")
