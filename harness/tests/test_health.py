import os

import httpx

from harness.app import create_app
from harness.config import Settings


async def test_health_ok() -> None:
    # Given a running database and a started application.
    url = os.environ.get(
        "HARNESS_TEST_DATABASE_URL",
        "postgresql://postgres:postgres@localhost:5434/harness_test",
    )
    app = create_app(Settings(database_url=url, llm_provider="scripted"))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            # When readiness is requested.
            response = await client.get("/harness/health")
    # Then the successful database probe is reported.
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_health_503_when_db_down() -> None:
    # Given an unreachable database.
    app = create_app(Settings(
        database_url="postgresql://postgres:postgres@localhost:1/x",
        llm_provider="scripted",
    ))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            # When readiness is requested.
            response = await client.get("/harness/health")
    # Then the HTTP service is available but not ready.
    assert response.status_code == 503
    assert response.json()["detail"]
