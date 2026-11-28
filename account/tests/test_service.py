import base64
import json
import time
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from threading import Barrier

import pytest
import requests
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from google.auth import crypt, jwt

from service import google_access, workspace
from service.main import create_app
from service.storage import Store


@pytest.fixture
def backend(monkeypatch, tmp_path):
    monkeypatch.setattr("service.settings.ROOT", tmp_path)
    for name, value in {
        "DATABASE_URL": "sqlite:///" + str(tmp_path / "isolated.db"),
        "GOOGLE_SERVER_CLIENT_ID": "test-server-client",
        "GOOGLE_IOS_CLIENT_ID": "",
        "GOOGLE_CLIENT_SECRET": "test-only",
        "ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "INTERNAL_TOKEN": "internal-test",
        "DEV_LOGIN_ENABLED": "true",
    }.items():
        monkeypatch.setenv(name, value)
    with TestClient(create_app(), base_url="http://account") as client:
        yield client


def test_dev_login_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr("service.settings.ROOT", tmp_path)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "isolated.db"))
    monkeypatch.setenv("DEV_LOGIN_ENABLED", "false")
    with TestClient(create_app()) as client:
        response = client.post("/api/auth/dev", json={"name": "테스터"})
    assert response.status_code == 404


def test_dev_login_same_name_is_same_user(backend):
    one, two = [
        backend.post("/api/auth/dev", json={"name": "동명이인"}).json()
        for _ in range(2)
    ]
    other = backend.post("/api/auth/dev", json={"name": "다른 이름"}).json()
    assert one["user"]["user_id"] == two["user"]["user_id"]
    assert one["access_token"] != two["access_token"]
    assert other["user"]["user_id"] != one["user"]["user_id"]
    assert [one["is_new_user"], two["is_new_user"], other["is_new_user"]] == [
        True, False, True
    ]


@pytest.mark.parametrize("subject", [None, "google-1"])
def test_concurrent_sign_in_reports_one_new_user(tmp_path, subject):
    store = Store("sqlite:///" + str(tmp_path / "account.db"))
    ready = Barrier(2)

    def sign_in():
        ready.wait(timeout=5)
        return store.sign_in("Tester", subject=subject)

    try:
        store.prepare()
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(sign_in) for _ in range(2)]
            one, two = [future.result() for future in futures]
        assert one["user"]["user_id"] == two["user"]["user_id"]
        assert one["access_token"] != two["access_token"]
        assert sorted([one["is_new_user"], two["is_new_user"]]) == [False, True]
    finally:
        store.engine.dispose()


def test_session_isolation_and_logout(backend):
    one, two = [
        backend.post("/api/auth/dev", json={"name": name}).json()
        for name in ("첫째", "둘째")
    ]
    first = {"Authorization": "Bearer " + one["access_token"]}
    second = {"Authorization": "Bearer " + two["access_token"]}
    assert backend.get("/api/me").status_code == 401
    assert (
        backend.patch(
            "/api/me", headers=first, json={"age": 26, "phone": "010-0000-0000"}
        ).status_code
        == 200
    )
    assert (
        backend.patch("/api/me", headers=first, json={"phone": None}).json()["profile"][
            "age"
        ]
        == 26
    )
    assert backend.get("/api/me", headers=second).json()["profile"]["age"] is None
    assert backend.post("/api/auth/logout", headers=first).status_code == 204
    assert backend.get("/api/me", headers=first).status_code == 401
    assert backend.get("/api/me", headers=second).status_code == 200


def test_profile_patch_ignores_unknown_fields_and_preserves_values(backend):
    login = backend.post("/api/auth/dev", json={"name": "테스터"}).json()
    auth = {"Authorization": "Bearer " + login["access_token"]}
    response = backend.patch(
        "/api/me",
        headers=auth,
        json={"occupation": "  소프트웨어 개발자 ", "age": 25, "income": "ignored"},
    )
    assert response.status_code == 200
    assert response.json()["profile"] == {
        "age": 25,
        "phone": None,
        "occupation": "  소프트웨어 개발자 ",
    }
    assert backend.get("/api/me", headers=auth).json() == response.json()
    tool = backend.post(
        "/mcp",
        headers={
            "X-Internal-Token": "internal-test",
            "X-User-Id": login["user"]["user_id"],
            "Accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "profile_get", "arguments": {}},
        },
    ).json()["result"]["structuredContent"]
    assert tool == {"name": "테스터", **response.json()["profile"]}

    response = backend.patch("/api/me", headers=auth, json={"occupation": None})
    assert response.json()["profile"] == {"age": 25, "phone": None, "occupation": None}
    assert backend.patch("/api/me", headers=auth, json={"age": "25"}).status_code == 422


def test_schema_upgrade_keeps_legacy_profile_values(tmp_path):
    store = Store("sqlite:///" + str(tmp_path / "account.db"))
    try:
        store.prepare()
        store.sign_in("Tester")
        with store.engine.begin() as conn:
            conn.exec_driver_sql("ALTER TABLE users DROP COLUMN occupation")
            conn.exec_driver_sql("ALTER TABLE users ADD COLUMN income VARCHAR")
            conn.exec_driver_sql("UPDATE users SET age = 25, income = 'legacy'")

        store.prepare()
        store.prepare()
        assert store.sign_in("Tester")["user"]["profile"] == {
            "age": 25,
            "phone": None,
            "occupation": None,
        }
        with store.engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT income FROM users").scalar_one() == "legacy"
    finally:
        store.engine.dispose()


def test_google_login_validates_token_audience(backend, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )

    def certs(session, method, url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({"local-key": public.decode()}).encode()
        return response

    monkeypatch.setattr(requests.Session, "request", certs)

    def login(audience, name="Tester"):
        now = int(time.time())
        token = jwt.encode(
            crypt.RSASigner(key, key_id="local-key"),
            {
                "aud": audience,
                "iss": "https://accounts.google.com",
                "sub": "google-1",
                "email": "test@example.org",
                "email_verified": True,
                "name": name,
                "iat": now - 5,
                "exp": now + 240,
            },
        )
        return backend.post("/api/auth/google", json={"id_token": token.decode()})

    assert login("unregistered-client").status_code == 401
    accepted = login("test-server-client")
    assert accepted.status_code == 200
    assert accepted.json()["is_new_user"] is True
    repeated = login("test-server-client", "Updated name").json()
    assert repeated["is_new_user"] is False
    assert repeated["user"]["user_id"] == accepted.json()["user"]["user_id"]
    assert repeated["user"]["name"] == "Updated name"


def test_connect_read_and_revoke(backend, monkeypatch):
    monkeypatch.setattr(
        google_access.GoogleAccess,
        "verify",
        lambda *args: {
            "sub": "sample",
            "email": "sample@example.org",
            "email_verified": True,
        },
    )

    def provider(method, url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        form = kwargs["data"]
        if url.endswith("/revoke"):
            assert form["token"] == "refresh"
            data = {}
        else:
            data = {"access_token": "short", "scope": google_access.SCOPES["gmail"]}
            if form["grant_type"] == "authorization_code":
                data.update(refresh_token="refresh", id_token="sample-id")
        response._content = json.dumps(data).encode()
        return response

    monkeypatch.setattr(google_access, "send", provider)
    login = backend.post("/api/auth/google", json={"id_token": "sample-id"}).json()
    auth = {"Authorization": "Bearer " + login["access_token"]}
    url = "/api/integrations/google"
    assert (
        backend.post(
            url, headers=auth, json={"code": "one-time", "service": "calendar"}
        ).status_code
        == 403
    )
    assert backend.post(
        url, headers=auth, json={"code": "one-time", "service": "gmail"}
    ).json()["google"]["connected"]
    email = EmailMessage()
    email.set_content("회의 시간 안내")
    monkeypatch.setattr(
        workspace,
        "read_api",
        lambda *args: {"raw": base64.urlsafe_b64encode(email.as_bytes()).decode()},
    )
    rpc = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "gmail_read", "arguments": {"message_id": "abc"}},
    }
    headers = {
        "X-User-Id": login["user"]["user_id"],
        "Accept": "application/json, text/event-stream",
    }
    assert backend.post("/mcp", headers=headers, json=rpc).status_code == 401
    headers["X-Internal-Token"] = "internal-test"
    read = backend.post("/mcp", headers=headers, json=rpc).json()["result"][
        "structuredContent"
    ]
    assert read["body"].strip() == "회의 시간 안내"
    assert (
        backend.post(url + "/disconnect", headers=auth).json()["google"]["services"]
        == []
    )
    failed = backend.post("/mcp", headers=headers, json=rpc).json()["result"]
    assert failed["isError"] is True
    assert failed["content"][0]["text"].startswith("google_error: ")


def test_blank_dotenv_client_id_takes_precedence(monkeypatch, tmp_path):
    from service.settings import load_local_settings

    monkeypatch.setattr("service.settings.ROOT", tmp_path)
    monkeypatch.setenv("GOOGLE_SERVER_CLIENT_ID", "env-client")
    (tmp_path / ".env").write_text("GOOGLE_SERVER_CLIENT_ID=\n")
    assert load_local_settings()["GOOGLE_SERVER_CLIENT_ID"] == ""
