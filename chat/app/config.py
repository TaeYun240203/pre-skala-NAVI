import os
from dataclasses import dataclass

DEFAULT_HARNESS_TRIGGER_URL = "http://harness/harness/v1/triggers"
DEFAULT_BACKEND_URL = "http://account"


@dataclass(frozen=True)
class Settings:
    database_url: str
    harness_trigger_url: str | None
    backend_url: str | None
    app_token: str | None
    internal_token: str | None = None


def _optional(name: str) -> str | None:
    return os.environ.get(name) or None


def _defaulted(name: str, default: str) -> str | None:
    """없으면 기본 주소를 쓰고, 빈 값을 넣으면 끈다."""
    value = os.environ.get(name)
    if value is None:
        return default
    return value or None


def load_settings() -> Settings:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("환경변수 DATABASE_URL이 비어 있어 서버를 띄울 수 없다")
    return Settings(
        database_url=database_url,
        harness_trigger_url=_defaulted("HARNESS_TRIGGER_URL", DEFAULT_HARNESS_TRIGGER_URL),
        backend_url=_defaulted("BACKEND_URL", DEFAULT_BACKEND_URL),
        app_token=_optional("APP_TOKEN"),
        internal_token=_optional("INTERNAL_TOKEN"),
    )
