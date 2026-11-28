def test_t33_health_get_only(client):
    response = client.get("/vault/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert client.head("/vault/health").status_code == 405
