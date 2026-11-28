import os
from dataclasses import dataclass

DEFAULT_BACKEND_URL = "http://account"


@dataclass(frozen=True)
class Settings:
    backend_url: str
    app_token: str | None
    internal_token: str | None


def load_settings():
    backend_url = os.environ.get("BACKEND_URL", "").strip().rstrip("/").strip()
    return Settings(
        backend_url or DEFAULT_BACKEND_URL,
        os.environ.get("APP_TOKEN") or None,
        os.environ.get("INTERNAL_TOKEN") or None,
    )
