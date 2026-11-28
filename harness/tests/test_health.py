import logging
import os

import httpx
import pytest

from harness.app import create_app
from harness.config import Settings

URL = os.environ.get("HARNESS_TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5434/harness_test")
SECRET = "sk-test-health-secret-7731"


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
    assert response.json() == {"status": "ok", "llm": "scripted"}


@pytest.mark.parametrize(("provider", "key", "state"), [
    ("none", None, "unconfigured"),
    ("openai", "OPENAI_API_KEY", "openai"),
    ("anthropic", "ANTHROPIC_API_KEY", "anthropic"),
])
async def test_health_reports_llm_state(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
    provider: str, key: str | None, state: str,
) -> None:
    # Given a provider choice, with its key only when the provider needs one.
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    if key:
        monkeypatch.setenv(key, SECRET)
    app = create_app(Settings(database_url=URL, llm_provider=provider))
    with caplog.at_level(logging.DEBUG):
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                # When readiness is requested.
                response = await client.get("/harness/health")
    # Then the service is ready and names its LLM state, warning once when there is no model.
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "llm": state}
    warnings = [r for r in caplog.records if r.name == "harness.app" and r.levelno == logging.WARNING]
    if provider == "none":
        assert len(warnings) == 1
        assert "OPENAI_API_KEY" in warnings[0].getMessage() and "ANTHROPIC_API_KEY" in warnings[0].getMessage()
    else:
        assert warnings == []
    assert SECRET not in caplog.text and SECRET not in response.text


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
