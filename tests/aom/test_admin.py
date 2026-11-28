import asyncio
import hashlib

import pytest
from fastapi.testclient import TestClient

from aom import db, routes
from main import app

client = TestClient(app)
URL = "/aom/admin/config"


@pytest.fixture(autouse=True)
def admin_hash(monkeypatch):
    monkeypatch.setattr(routes, "ADMIN_PASSWORD_SHA256", hashlib.sha256(b"pw").hexdigest())


def test_admin_sets_key(db_url):
    r = client.post(URL, json={"password": "pw", "key": "SONIOX_API_KEY", "value": "k1"})
    assert r.status_code == 204
    assert asyncio.run(db.get_config("SONIOX_API_KEY")) == "k1"


def test_admin_wrong_password(db_url):
    r = client.post(URL, json={"password": "nope", "key": "SONIOX_API_KEY", "value": "k1"})
    assert r.status_code == 403
    assert asyncio.run(db.get_config("SONIOX_API_KEY")) is None


def test_admin_unknown_key(db_url):
    r = client.post(URL, json={"password": "pw", "key": "PATH", "value": "x"})
    assert r.status_code == 400


def test_admin_empty_hash_refuses_all(db_url, monkeypatch):
    monkeypatch.setattr(routes, "ADMIN_PASSWORD_SHA256", "")
    r = client.post(URL, json={"password": "", "key": "SONIOX_API_KEY", "value": "k1"})
    assert r.status_code == 403
