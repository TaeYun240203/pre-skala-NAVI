import json
from types import SimpleNamespace

import pytest
import requests
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from service import google_access
from service.main import create_app
from service.storage import Store, permissions


def google_reply(body=None, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body or {}).encode()
    return response


@pytest.fixture(autouse=True)
def disable_mail_polling(monkeypatch):
    monkeypatch.setenv("MAIL_POLL_SECONDS", "0")


@pytest.fixture
def google_backend(monkeypatch, tmp_path):
    database = "sqlite:///" + str(tmp_path / "writes.db")
    key = Fernet.generate_key()
    monkeypatch.setattr("service.settings.ROOT", tmp_path)
    for name, value in {
        "DATABASE_URL": database, "ENCRYPTION_KEY": key.decode(),
        "INTERNAL_TOKEN": "write-test", "DEV_LOGIN_ENABLED": "true",
        "GOOGLE_SERVER_CLIENT_ID": "test-client", "GOOGLE_CLIENT_SECRET": "test-secret",
    }.items():
        monkeypatch.setenv(name, value)
    state = SimpleNamespace(
        calls=[], scope=" ".join(google_access.SCOPES.values()),
        refresh_token=None, handler=None,
    )

    def provider(method, url, **kwargs):
        if url == google_access.TOKEN_ENDPOINT:
            body = {"access_token": "private-access-token"}
            if state.scope is not None:
                body["scope"] = state.scope
            if state.refresh_token:
                body["refresh_token"] = state.refresh_token
            return google_reply(body)
        state.calls.append((method, url, kwargs))
        if state.handler is None:
            pytest.fail(f"Unexpected Google request: {method} {url}")
        return state.handler(method, url, **kwargs)

    monkeypatch.setattr(google_access.requests, "request", provider)
    with TestClient(create_app(), base_url="http://account") as client:
        user = client.post("/api/auth/dev", json={"name": "Writer"}).json()["user"]
        store = Store(database)
        state.store = store
        state.client = client
        state.owner = int(user["user_id"][2:])
        state.headers = {
            "X-User-Id": user["user_id"], "X-Internal-Token": "write-test",
            "Accept": "application/json, text/event-stream",
        }
        with store.engine.begin() as conn:
            conn.execute(permissions.insert(), [
                {"owner": state.owner, "service": service,
                 "credential": Fernet(key).encrypt(b"private-refresh-token")}
                for service in ("calendar", "gmail")
            ])

        def call(name, **arguments):
            response = client.post("/mcp", headers=state.headers, json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            })
            assert response.status_code == 200
            assert "private-access-token" not in response.text
            assert "private-refresh-token" not in response.text
            return response.json()["result"]

        state.call = call
        try:
            yield state
        finally:
            store.engine.dispose()
