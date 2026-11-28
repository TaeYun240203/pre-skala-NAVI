from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


def test_health_ok(db_url):
    r = client.get("/aom/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_health_db_down(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://x:x@127.0.0.1:1/x")
    r = client.get("/aom/health")
    assert r.status_code == 503
    assert r.json() == {"status": "db_error"}
