import base64
import binascii
import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    backend_url: str
    vault_key: bytes = field(repr=False)
    computer_browse_url: str | None


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"환경변수 {name}을(를) 설정해 주세요.")
    return value


def load_settings() -> Settings:
    database_url = _required("DATABASE_URL")
    backend_url = _required("BACKEND_URL").rstrip("/")
    encoded_key = _required("VAULT_KEY")
    try:
        vault_key = base64.b64decode(encoded_key, validate=True)
    except binascii.Error, ValueError:
        raise RuntimeError("VAULT_KEY의 base64 형식이 올바르지 않습니다.") from None
    if len(vault_key) != 32:
        raise RuntimeError("VAULT_KEY는 디코딩하면 32바이트여야 합니다.")
    return Settings(
        database_url=database_url,
        backend_url=backend_url,
        vault_key=vault_key,
        computer_browse_url=os.getenv("COMPUTER_BROWSE_URL", "").strip() or None,
    )
