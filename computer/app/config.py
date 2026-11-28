import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    backend_url: str
    app_token: str | None


def load_settings():
    backend_url = os.environ.get("BACKEND_URL", "").strip().rstrip("/").strip()
    if not backend_url:
        raise RuntimeError("BACKEND_URL에 백엔드 주소를 지정해 주세요.")
    return Settings(backend_url, os.environ.get("APP_TOKEN") or None)
