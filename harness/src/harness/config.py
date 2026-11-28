"""Environment configuration parsed once at application startup."""

import os
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ConfigurationError(RuntimeError):
    """Required application configuration is absent."""


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    port: int = Field(default=8000, ge=1, le=65535)
    database_url: str
    llm_provider: Literal["openai", "anthropic", "scripted"]
    openai_model: str = "gpt-6.1-sol"
    model: str = "claude-opus-5-5"
    embed_model: str = "text-embedding-3-small"
    embed_dims: int = Field(default=1536, gt=0)
    chat_mcp_url: str | None = "http://chat/chat/mcp"
    backend_mcp_url: str | None = "http://account/mcp"
    backend_url: str | None = "http://account"
    internal_token: str | None = None
    computer_mcp_url: str | None = None
    vault_mcp_url: str | None = None
    max_steps: int = Field(default=12, gt=0)
    turn_timeout_s: float = Field(default=120, gt=0)
    max_tokens: int = Field(default=4096, gt=0)

    @classmethod
    def from_env(cls) -> "Settings":
        """Select the provider and parse all configured environment values."""
        values = {
            name: os.environ[env_name]
            for name in cls.model_fields
            if (env_name := "HARNESS_" + name.upper()) in os.environ
        }
        for name in (
            "chat_mcp_url", "backend_mcp_url", "backend_url",
            "computer_mcp_url", "vault_mcp_url", "internal_token",
        ):
            if name.upper() in os.environ:
                values[name] = os.environ[name.upper()]
        if not values.get("database_url"):
            values["database_url"] = os.environ.get("DATABASE_URL", "")
        if not values["database_url"]:
            raise ConfigurationError("Set HARNESS_DATABASE_URL or DATABASE_URL")
        if not values.get("llm_provider"):
            if os.environ.get("OPENAI_API_KEY"):
                values["llm_provider"] = "openai"
            elif os.environ.get("ANTHROPIC_API_KEY"):
                values["llm_provider"] = "anthropic"
            else:
                raise ConfigurationError(
                    "Set HARNESS_LLM_PROVIDER or OPENAI_API_KEY or ANTHROPIC_API_KEY"
                )
        return cls.model_validate(values)
