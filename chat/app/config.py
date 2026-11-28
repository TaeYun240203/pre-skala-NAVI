import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    harness_trigger_url: str | None
    app_token: str | None


def _optional(name: str) -> str | None:
    return os.environ.get(name) or None


def load_settings() -> Settings:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("환경변수 DATABASE_URL이 비어 있어 서버를 띄울 수 없다")
    return Settings(
        database_url=database_url,
        harness_trigger_url=_optional("HARNESS_TRIGGER_URL"),
        app_token=_optional("APP_TOKEN"),
    )
