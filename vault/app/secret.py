import json
import re
from secrets import token_bytes

import pyotp
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class _VaultTOTP(pyotp.TOTP):
    min_secret_length_bits = 0


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def seal(key: bytes, user_id: str, kind: str, site: str, values: dict) -> bytes:
    nonce = token_bytes(12)
    aad = _json_bytes([user_id, kind, site])
    return nonce + AESGCM(key).encrypt(nonce, _json_bytes(values), aad)


def unseal(key: bytes, user_id: str, kind: str, site: str, sealed: bytes) -> dict:
    try:
        aad = _json_bytes([user_id, kind, site])
        plaintext = AESGCM(key).decrypt(sealed[:12], sealed[12:], aad)
        values = json.loads(plaintext.decode("utf-8"))
    except InvalidTag, ValueError, RecursionError:
        raise ValueError("저장된 항목을 해독할 수 없습니다.") from None
    if isinstance(values, dict):
        return values
    raise ValueError("저장된 항목이 JSON 객체가 아닙니다.")


def check_seed(value: object) -> bool:
    if not isinstance(value, str):
        return False
    seed = value.rstrip("=")
    return (
        len(seed) % 8 not in {1, 3, 6}
        and re.fullmatch(r"[A-Z2-7]{1,256}", seed) is not None
    )


def totp_code(seed: str, timestamp: float) -> str:
    return _VaultTOTP(seed.rstrip("=")).at(timestamp)
