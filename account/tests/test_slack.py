import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from service import slack_access
from service.main import create_app
from service.storage import Store, slack_connections

REDIRECT_URI = "https://app.example.org/api/integrations/slack/callback"
PUBLIC_CHANNEL = {
    "id": "CPUBLIC",
    "name": "general",
    "is_channel": True,
    "is_private": False,
}
PRIVATE_CHANNEL = {
    "id": "CPRIVATE",
    "name": "private",
    "is_channel": True,
    "is_private": True,
}


@pytest.fixture
def service(monkeypatch, tmp_path):
    database_url = "sqlite:///" + str(tmp_path / "account.db")
    monkeypatch.setattr("service.settings.ROOT", tmp_path)
    for name, value in {
        "DATABASE_URL": database_url,
        "DEV_LOGIN_ENABLED": "true",
        "INTERNAL_TOKEN": "test-internal",
        "ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "SLACK_CLIENT_ID": "test-app-id",
        "SLACK_CLIENT_SECRET": "test-app-secret",
        "SLACK_REDIRECT_URI": REDIRECT_URI,
    }.items():
        monkeypatch.setenv(name, value)
    with TestClient(create_app(), base_url="http://account") as client:
        yield client, database_url


def sign_in(client, name):
    data = client.post("/api/auth/dev", json={"name": name}).json()
    return {"Authorization": "Bearer " + data["access_token"]}, data["user"]["user_id"]


def start(client, auth):
    result = client.post("/api/integrations/slack/authorize", headers=auth)
    assert result.status_code == 200
    url = urlsplit(result.json()["authorization_url"])
    assert (url.scheme, url.netloc, url.path) == (
        "https",
        "slack.com",
        "/oauth/v2/authorize",
    )
    params = parse_qs(url.query)
    assert params["redirect_uri"] == [REDIRECT_URI]
    assert params["user_scope"] == ["channels:read,channels:history"]
    assert set(params) == {"redirect_uri", "user_scope", "client_id", "state"}
    return {"code": "one-time-code", "state": params["state"][0]}


def tool(client, user_id, name, arguments=None):
    result = client.post(
        "/mcp",
        headers={
            "X-Internal-Token": "test-internal",
            "X-User-Id": user_id,
            "Accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        },
    )
    assert result.status_code == 200
    return result.json()["result"]


def reply(body):
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps({"ok": True, **body}).encode()
    return response


def user_token(access="test-access", **fields):
    return {
        "id": "UTEST",
        "scope": "channels:read,channels:history",
        "token_type": "user",
        "access_token": access,
        **fields,
    }


def test_slack_connection_is_session_bound_and_single_use(service, monkeypatch):
    client, database_url = service
    events = []

    def provider(method, url, **kwargs):
        assert method == "POST" and url == "https://slack.com/api/oauth.v2.access"
        form = kwargs["data"]
        events.append(form["code"])
        assert form["redirect_uri"] == REDIRECT_URI
        return reply(
            {"team": {"id": "TTEST", "name": "Team"}, "authed_user": user_token()}
        )

    monkeypatch.setattr(slack_access.requests, "request", provider)
    auth, _ = sign_in(client, "First")
    other, _ = sign_in(client, "Second")
    assert client.post("/api/integrations/slack/authorize").status_code == 401
    payload = start(client, auth)
    payload["code"] = "one+time&code=1"
    callback = client.get(REDIRECT_URI, params=payload, follow_redirects=False)
    assert callback.status_code == 302
    target = urlsplit(callback.headers["Location"])
    assert target._replace(query="").geturl() == "mrskala://slack/callback"
    assert parse_qs(target.query) == {key: [value] for key, value in payload.items()}
    assert events == []
    route = "/api/integrations/slack"
    assert client.post(route, headers=other, json=payload).status_code == 400
    assert events == []

    created = client.post(route, headers=auth, json=payload)
    assert created.status_code == 200
    assert created.json()["slack"] == {
        "connected": True,
        "status": "connected",
        "team_id": "TTEST",
        "team_name": "Team",
        "slack_user_id": "UTEST",
    }
    assert created.json()["google"]["connected"] is False
    assert client.post(route, headers=auth, json=payload).status_code == 400
    assert events == ["one+time&code=1"]
    assert not client.get("/api/integrations", headers=other).json()["slack"][
        "connected"
    ]
    assert (
        client.post(route, headers=other, json=start(client, other)).status_code == 409
    )

    store = Store(database_url)
    try:
        with store.engine.connect() as conn:
            token = (
                conn.execute(slack_connections.select()).mappings().one()["credential"]
            )
        assert b"test-access" not in token
        assert b"test-access" not in created.content
    finally:
        store.engine.dispose()


@pytest.mark.parametrize("state", [None, "returned-state"])
def test_slack_callback_forwards_denial_to_app(service, state):
    client, _ = service
    params = {"error": "access_denied"}
    if state is not None:
        params["state"] = state
    response = client.get(
        REDIRECT_URI, params={**params, "extra": "ignored"}, follow_redirects=False
    )
    assert response.status_code == 302
    target = urlsplit(response.headers["Location"])
    assert target._replace(query="").geturl() == "mrskala://slack/callback"
    assert parse_qs(target.query) == {key: [value] for key, value in params.items()}


@pytest.mark.parametrize("params", [{}, {"code": "code-only"}, {"state": "state-only"}])
def test_incomplete_slack_callback_returns_bad_request(service, params):
    client, _ = service
    response = client.get(REDIRECT_URI, params=params, follow_redirects=False)
    assert response.status_code == 400
    assert "Location" not in response.headers


def test_slack_mcp_lists_and_reads_public_channels_after_rotation(service, monkeypatch):
    client, _ = service
    calls = []

    def provider(method, url, **kwargs):
        action = url.rsplit("/", 1)[-1]
        token = kwargs["headers"].get("Authorization")
        calls.append((action, token))
        if action == "oauth.v2.access":
            form = kwargs["data"]
            if "code" in form:
                return reply(
                    {
                        "team": {"id": "TTEST", "name": "Team"},
                        "authed_user": user_token(
                            refresh_token="test-refresh", expires_in=30
                        ),
                    }
                )
            assert form["grant_type"] == "refresh_token"
            assert form["refresh_token"] == "test-refresh"
            return reply(
                user_token(
                    "rotated-access", refresh_token="rotated-refresh", expires_in=43200
                )
            )
        if action == "auth.revoke":
            return reply({"revoked": True})
        assert method == "GET" and token == "Bearer rotated-access"
        if action == "conversations.list":
            assert kwargs["params"]["types"] == "public_channel"
            return reply(
                {
                    "channels": [PUBLIC_CHANNEL, PRIVATE_CHANNEL],
                    "response_metadata": {"next_cursor": "page-2"},
                }
            )
        if action == "conversations.info":
            channel = kwargs["params"]["channel"]
            return reply(
                {"channel": PUBLIC_CHANNEL if channel == "CPUBLIC" else PRIVATE_CHANNEL}
            )
        assert action == "conversations.history"
        assert kwargs["params"] == {
            "channel": "CPUBLIC",
            "limit": 2,
            "cursor": "message-page",
        }
        return reply(
            {
                "messages": [
                    {"user": "UTEST", "text": "시연 준비", "ts": "1700000000.001"}
                ]
            }
        )

    monkeypatch.setattr(slack_access.requests, "request", provider)
    auth, user_id = sign_in(client, "First")
    _, other = sign_in(client, "Second")
    route = "/api/integrations/slack"
    assert client.post(route, headers=auth, json=start(client, auth)).status_code == 200

    assert tool(client, other, "slack_list_channels")["isError"] is True
    result = tool(client, user_id, "slack_list_channels")["structuredContent"]
    assert result == {
        "channels": [{"id": "CPUBLIC", "name": "general"}],
        "next_cursor": "page-2",
    }
    blocked = tool(client, user_id, "slack_read_channel", {"channel_id": "CPRIVATE"})
    assert blocked["isError"] is True
    assert blocked["content"][0]["text"].startswith("slack_error: ")
    assert all(action != "conversations.history" for action, _ in calls)

    result = tool(
        client,
        user_id,
        "slack_read_channel",
        {"channel_id": "CPUBLIC", "limit": 2, "cursor": "message-page"},
    )["structuredContent"]
    assert result["messages"] == [
        {"user": "UTEST", "text": "시연 준비", "ts": "1700000000.001"}
    ]
    assert not client.post(route + "/disconnect", headers=auth).json()["slack"][
        "connected"
    ]
    assert tool(client, user_id, "slack_list_channels")["isError"] is True
    assert calls.count(("oauth.v2.access", None)) == 2
    assert [token for action, token in calls if action == "auth.revoke"] == [
        "Bearer rotated-refresh",
        "Bearer rotated-access",
    ]


def test_expired_slack_state_is_rejected_without_exchange(service, monkeypatch):
    client, _ = service
    start_time = 1_800_000_000
    monkeypatch.setattr(slack_access, "time", SimpleNamespace(time=lambda: start_time))
    auth, _ = sign_in(client, "First")
    payload = start(client, auth)
    start_time += 601

    def unexpected_request(*args, **kwargs):
        pytest.fail("Expired state must not reach Slack")

    monkeypatch.setattr(slack_access.requests, "request", unexpected_request)
    assert (
        client.post("/api/integrations/slack", headers=auth, json=payload).status_code
        == 400
    )


SLACK = "/api/integrations/slack"


def consent_response(**fields):
    return reply({"team": {"id": "TTEST"}, "authed_user": user_token(**fields)})


def connect(client, auth):
    response = client.post(SLACK, headers=auth, json=start(client, auth))
    assert response.status_code == 200
    return response.json()["slack"]


def status(client, auth):
    return client.get("/api/integrations", headers=auth).json()["slack"]["status"]


@pytest.mark.parametrize("rotating", [False, True])
def test_disconnect_retries_only_unconfirmed_tokens(service, monkeypatch, rotating):
    client, _ = service
    auth, user_id = sign_in(client, "Tester")
    revoked = []

    def provider(method, url, **kwargs):
        if url.endswith("/oauth.v2.access"):
            fields = (
                {"refresh_token": "refresh", "expires_in": 3600} if rotating else {}
            )
            return consent_response(**fields)
        assert url.endswith("/auth.revoke")
        token = kwargs["headers"]["Authorization"]
        revoked.append(token)
        if token == "Bearer test-access" and revoked.count(token) == 1:
            return reply({"ok": False, "error": "invalid_auth"})
        return reply({"revoked": True})

    monkeypatch.setattr(slack_access.requests, "request", provider)
    connect(client, auth)
    pending = start(client, auth)
    assert client.post(SLACK + "/disconnect", headers=auth).status_code == 403
    assert status(client, auth) == "disconnect_pending"
    assert tool(client, user_id, "slack_list_channels")["isError"]
    assert client.post(SLACK, headers=auth, json=pending).status_code == 400
    assert client.post(SLACK + "/authorize", headers=auth).status_code == 409
    assert (
        client.post(SLACK + "/disconnect", headers=auth).json()["slack"]["status"]
        == "disconnected"
    )
    assert revoked.count("Bearer test-access") == 2
    assert revoked.count("Bearer refresh") == int(rotating)


@pytest.mark.parametrize(
    ("error", "rotating", "expected"),
    [
        ("token_revoked", False, "reconnect_required"),
        ("invalid_refresh_token", True, "reconnect_required"),
        ("invalid_auth", False, "connected"),
    ],
)
def test_provider_error_updates_only_definitive_token_failures(
    service, monkeypatch, error, rotating, expected
):
    client, _ = service
    auth, user_id = sign_in(client, "Tester")

    def provider(method, url, **kwargs):
        if url.endswith("/oauth.v2.access") and "code" in kwargs["data"]:
            fields = {"refresh_token": "refresh", "expires_in": 30} if rotating else {}
            return consent_response(**fields)
        return reply({"ok": False, "error": error})

    monkeypatch.setattr(slack_access.requests, "request", provider)
    connect(client, auth)
    assert tool(client, user_id, "slack_list_channels")["isError"]
    assert status(client, auth) == expected
    assert connect(client, auth)["status"] == "connected"


def test_disconnect_cancels_consent_for_all_sessions_of_one_user(service, monkeypatch):
    client, db_url = service
    store = Store(db_url)
    try:
        tokens = [
            store.sign_in("Tester", subject="tester")["access_token"] for _ in range(2)
        ]
    finally:
        store.engine.dispose()
    first, second = [{"Authorization": "Bearer " + token} for token in tokens]
    other, _ = sign_in(client, "Other")
    pending = [(auth, start(client, auth)) for auth in (first, second, other)]
    monkeypatch.setattr(
        slack_access.requests, "request", lambda *a, **kw: consent_response()
    )
    assert client.post(SLACK + "/disconnect", headers=first).status_code == 200
    for auth, payload in pending[:2]:
        assert client.post(SLACK, headers=auth, json=payload).status_code == 400
    assert client.post(SLACK, headers=other, json=pending[2][1]).status_code == 200


def test_disconnect_waits_for_inflight_consent(service, monkeypatch):
    client, _ = service
    auth, _ = sign_in(client, "Tester")
    exchange_started, disconnect_started, finish_exchange = Event(), Event(), Event()
    revoked = []
    disconnect = slack_access.SlackAccess.disconnect

    def notify_disconnect(self, owner):
        disconnect_started.set()
        return disconnect(self, owner)

    def provider(method, url, **kwargs):
        if url.endswith("/oauth.v2.access"):
            exchange_started.set()
            assert finish_exchange.wait(5)
            return consent_response()
        assert url.endswith("/auth.revoke")
        revoked.append(kwargs["headers"]["Authorization"])
        return reply({"revoked": True})

    monkeypatch.setattr(slack_access.SlackAccess, "disconnect", notify_disconnect)
    monkeypatch.setattr(slack_access.requests, "request", provider)
    payload = start(client, auth)
    with ThreadPoolExecutor(2) as pool:
        connecting = pool.submit(client.post, SLACK, headers=auth, json=payload)
        try:
            assert exchange_started.wait(5)
            removing = pool.submit(client.post, SLACK + "/disconnect", headers=auth)
            assert disconnect_started.wait(5)
        finally:
            finish_exchange.set()
        assert connecting.result().status_code == 200
        assert removing.result().json()["slack"]["status"] == "disconnected"
    assert status(client, auth) == "disconnected"
    assert revoked == ["Bearer test-access"]


def test_late_read_error_preserves_renewed_consent(service, monkeypatch):
    client, _ = service
    auth, user_id = sign_in(client, "Tester")
    reading, finish_read = Event(), Event()
    tokens = iter(["first", "second"])

    def provider(method, url, **kwargs):
        if url.endswith("/oauth.v2.access"):
            return consent_response(access=next(tokens))
        assert url.endswith("/conversations.list")
        if kwargs["headers"]["Authorization"] == "Bearer first":
            reading.set()
            assert finish_read.wait(5)
            return reply({"ok": False, "error": "token_revoked"})
        return reply({"channels": [PUBLIC_CHANNEL]})

    monkeypatch.setattr(slack_access.requests, "request", provider)
    connect(client, auth)
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(tool, client, user_id, "slack_list_channels")
        try:
            assert reading.wait(5)
            connect(client, auth)
        finally:
            finish_read.set()
        assert result.result()["isError"]
    assert status(client, auth) == "connected"
    assert not tool(client, user_id, "slack_list_channels")["isError"]


def test_schema_upgrade_preserves_connected_workspace(service, monkeypatch):
    client, db_url = service
    auth, _ = sign_in(client, "Tester")
    monkeypatch.setattr(
        slack_access.requests, "request", lambda *a, **kw: consent_response()
    )
    existing = connect(client, auth)
    store = Store(db_url)
    try:
        table = "slack_connections" if store.local else "account.slack_connections"
        with store.engine.begin() as conn:
            conn.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN connection_state")
        store.prepare()
        store.prepare()
        assert client.get("/api/integrations", headers=auth).json()["slack"] == existing
    finally:
        store.engine.dispose()


def test_expired_access_token_uses_available_refresh_grant(service, monkeypatch):
    client, _ = service
    auth, user_id = sign_in(client, "Tester")

    def provider(method, url, **kwargs):
        if url.endswith("/oauth.v2.access"):
            if "code" in kwargs["data"]:
                return consent_response(refresh_token="refresh", expires_in=3600)
            assert kwargs["data"]["refresh_token"] == "refresh"
            return reply(
                user_token("new-access", refresh_token="new-refresh", expires_in=3600)
            )
        assert url.endswith("/conversations.list")
        if kwargs["headers"]["Authorization"] == "Bearer test-access":
            return reply({"ok": False, "error": "token_expired"})
        return reply({"channels": [PUBLIC_CHANNEL]})

    monkeypatch.setattr(slack_access.requests, "request", provider)
    connect(client, auth)
    assert tool(client, user_id, "slack_list_channels")["isError"]
    assert status(client, auth) == "connected"
    assert not tool(client, user_id, "slack_list_channels")["isError"]
