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
    llm_provider: Literal["openai", "anthropic", "scripted", "none"]
    openai_model: str = "gpt-6.1-sol"
    search_model: str = Field(default_factory=lambda data: data["openai_model"])
    model: str = "claude-opus-5-5"
    embed_model: str = "text-embedding-3-small"
    embed_dims: int = Field(default=1536, gt=0)
    chat_mcp_url: str | None = "http://chat/chat/mcp"
    backend_mcp_url: str | None = "http://account/mcp"
    backend_url: str | None = "http://account"
    internal_token: str | None = None
    computer_mcp_url: str | None = None
    vault_mcp_url: str | None = None
    # Route tools (harness.adapters.maps): NAVER Cloud Maps and ODsay transit.
    ncp_maps_key_id: str | None = None
    ncp_maps_key: str | None = None
    odsay_api_key: str | None = None
    # Proactive defaults: seed 아침 브리핑·저녁 정리 per user; check upcoming events every watch_every_s (0 = off).
    briefings: bool = False
    watch_every_s: float = Field(default=0, ge=0)
    max_steps: int = Field(default=12, gt=0)
    turn_timeout_s: float = Field(default=120, gt=0)
    max_tokens: int = Field(default=4096, gt=0)
    kis_app_key: str | None = Field(default=None, repr=False)
    kis_app_secret: str | None = Field(default=None, repr=False)
    kis_env: Literal["real", "mock"] = "real"
    stock_check_time: str = Field(default="15:35", pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    stock_drop_pct: float = Field(default=0.0, ge=0, allow_inf_nan=False)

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
            "ncp_maps_key_id", "ncp_maps_key", "odsay_api_key",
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
                # No key yet (the Secret is optional): start, and fail each turn instead.
                values["llm_provider"] = "none"
        return cls.model_validate(values)
