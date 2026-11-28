import pytest
from pydantic import ValidationError

from harness.config import ConfigurationError, Settings


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    for key in os.environ:
        if key.startswith("HARNESS_") or key in (
            "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DATABASE_URL",
            "CHAT_MCP_URL", "BACKEND_MCP_URL", "BACKEND_URL",
            "COMPUTER_MCP_URL", "VAULT_MCP_URL", "INTERNAL_TOKEN",
        ):
            monkeypatch.delenv(key)
    monkeypatch.setenv("DATABASE_URL", "postgresql://fallback/db")


def test_provider_precedence(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    result = Settings.from_env()
    assert result.llm_provider == "openai"
    assert result.database_url == "postgresql://fallback/db"


def test_provider_anthropic(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    assert Settings.from_env().llm_provider == "anthropic"


def test_no_provider_and_no_key_selects_none(clean_env: None) -> None:
    assert Settings.from_env().llm_provider == "none"


def test_explicit_none_provider(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HARNESS_LLM_PROVIDER", "none")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    assert Settings.from_env().llm_provider == "none"


def test_unknown_provider_is_startup_error(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HARNESS_LLM_PROVIDER", "bogus")
    with pytest.raises(ValidationError, match="llm_provider"):
        Settings.from_env()


def test_missing_database_is_startup_error(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(ConfigurationError, match="DATABASE_URL"):
        Settings.from_env()


def test_env_overrides(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HARNESS_LLM_PROVIDER", "scripted")
    monkeypatch.setenv("HARNESS_DATABASE_URL", "postgresql://override/db")
    monkeypatch.setenv("HARNESS_PORT", "18000")
    monkeypatch.setenv("HARNESS_MAX_STEPS", "7")
    monkeypatch.setenv("CHAT_MCP_URL", "http://chat/mcp")
    result = Settings.from_env()
    assert (result.llm_provider, result.database_url, result.port, result.max_steps) == (
        "scripted", "postgresql://override/db", 18000, 7
    )
    assert result.chat_mcp_url == "http://chat/mcp"
    with pytest.raises(ValidationError):
        result.port = 18001


def test_internal_token_is_optional(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # Given explicit offline provider selection and no internal token.
    monkeypatch.setenv("HARNESS_LLM_PROVIDER", "scripted")
    # When environment configuration is parsed.
    result = Settings.from_env()
    # Then authentication is optional.
    assert result.internal_token is None


def test_internal_token_env_override(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # Given the partner's internal authentication variable.
    monkeypatch.setenv("HARNESS_LLM_PROVIDER", "scripted")
    monkeypatch.setenv("INTERNAL_TOKEN", "test-internal-token")
    # When environment configuration is parsed.
    result = Settings.from_env()
    # Then the token is available to the backend adapter.
    assert result.internal_token == "test-internal-token"


def test_backend_defaults_point_at_account_service(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # Given no backend URL overrides.
    monkeypatch.setenv("HARNESS_LLM_PROVIDER", "scripted")
    # When environment configuration is parsed.
    result = Settings.from_env()
    # Then both protocols use the account service.
    assert (result.backend_mcp_url, result.backend_url) == (
        "http://account/mcp", "http://account",
    )


def test_chat_default_is_in_cluster_service(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # Given no chat URL override.
    monkeypatch.setenv("HARNESS_LLM_PROVIDER", "scripted")
    # When environment configuration is parsed.
    result = Settings.from_env()
    # Then the chat service's MCP endpoint is selected.
    assert result.chat_mcp_url == "http://chat/chat/mcp"
