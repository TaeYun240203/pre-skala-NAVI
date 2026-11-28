import re

from psycopg_pool import AsyncConnectionPool

from . import db, secret, sites
from .errors import VaultError
from .timeutil import format_at

_FIELDS = {
    "login": ("username", "password", "totp_seed", "payment_password"),
    "card": ("card_number", "card_expiry", "card_cvc", "card_holder"),
}
_REQUIRED = {
    "login": ("username", "password"),
    "card": ("card_number", "card_expiry", "card_cvc"),
}
_ONBOARDING_FIELDS = {
    "nationality": ("국적", 80),
    "name": ("이름", 120),
    "age": ("나이", 3),
    "phone": ("전화번호", 32),
    "occupation": ("직업", 120),
}


_PROFILE_LABELS = {
    "age": "나이",
    "name": "이름",
    "nickname": "별명",
    "occupation": "직업",
    "phone": "전화번호",
    "income": "소득",
}
_PROFILE_KEYS = {label: field for field, label in _PROFILE_LABELS.items()}


def _valid_text(value: str, max_length: int) -> bool:
    return (
        1 <= len(value) <= max_length
        and re.search(r"[\x00\ud800-\udfff]", value) is None
    )


def _check_values(kind: str, values: object) -> list[str]:
    allowed = _FIELDS[kind]
    if (
        not isinstance(values, dict)
        or not values.keys() >= set(_REQUIRED[kind])
        or not values.keys() <= set(allowed)
        or not all(isinstance(value, str) for value in values.values())
    ):
        raise VaultError(
            "bad_values", 422, "항목 종류에 맞는 값 이름과 문자열을 보내 주세요."
        )

    if kind == "card":
        if not re.fullmatch(r"[0-9]{12,19}", values["card_number"]):
            raise VaultError(
                "bad_card_number", 422, "카드 번호는 숫자 12~19자리여야 합니다."
            )
        if not re.fullmatch(r"(?:0[1-9]|1[0-2])/[0-9]{2}", values["card_expiry"]):
            raise VaultError(
                "bad_card_expiry", 422, "유효기간은 두 자리 월과 연도로 입력해 주세요."
            )
        if not re.fullmatch(r"[0-9]{3,4}", values["card_cvc"]):
            raise VaultError(
                "bad_card_cvc", 422, "카드 보안 코드는 숫자 3~4자리여야 합니다."
            )
    elif "totp_seed" in values and not secret.check_seed(values["totp_seed"]):
        raise VaultError("bad_totp_seed", 422, "OTP 시드의 형식이 올바르지 않습니다.")

    for field in ("username", "password", "card_holder"):
        if field in values and not _valid_text(values[field], 256):
            raise VaultError(
                "bad_value", 422, "입력값의 길이 또는 문자를 확인해 주세요."
            )
    if "payment_password" in values and not _valid_text(values["payment_password"], 64):
        raise VaultError(
            "bad_payment_password", 422, "결제 비밀번호는 1~64자로 입력해 주세요."
        )
    return [field for field in allowed if field in values]


async def list_items(pool: AsyncConnectionPool, user_id: str) -> list[dict]:
    async with pool.connection() as conn:
        cursor = await conn.execute(
            """
            SELECT id, site, kind, label, fields, hint, updated_at
            FROM vault.items WHERE user_id = %s
            ORDER BY updated_at DESC, id DESC
            """,
            (user_id,),
        )
        return await cursor.fetchall()


async def put_item(
    pool: AsyncConnectionPool, key: bytes, user_id: str, body: dict
) -> dict:
    site = body.get("site")
    if not sites.check_site(site):
        raise VaultError(
            "bad_site", 422, "경로가 없는 HTTPS 사이트 주소를 입력해 주세요."
        )
    kind = body.get("kind")
    if not isinstance(kind, str) or kind not in _FIELDS:
        raise VaultError("bad_kind", 422, "로그인 또는 카드 항목을 선택해 주세요.")
    label = body.get("label")
    if not isinstance(label, str) or not _valid_text(label, 40):
        raise VaultError("bad_label", 422, "이름의 길이 또는 문자를 확인해 주세요.")
    values = body.get("values")
    fields = _check_values(kind, values)
    hint = values["card_number"][-4:] if kind == "card" else None
    return await _put_item(pool, key, user_id, site, kind, label, values, fields, hint)


async def _put_item(
    pool: AsyncConnectionPool,
    key: bytes,
    user_id: str,
    site: str,
    kind: str,
    label: str,
    values: dict,
    fields: list[str],
    hint: str | None,
) -> dict:
    sealed = secret.seal(key, user_id, kind, site, values)

    async with pool.connection() as conn:
        cursor = await conn.execute(
            """
            INSERT INTO vault.items (user_id, kind, site, label, fields, hint, sealed, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT ON CONSTRAINT items_user_site_kind DO UPDATE
            SET label = EXCLUDED.label, fields = EXCLUDED.fields, hint = EXCLUDED.hint,
                sealed = EXCLUDED.sealed, updated_at = EXCLUDED.updated_at
            RETURNING *
            """,
            (user_id, kind, site, label, fields, hint, sealed),
        )
        row = await cursor.fetchone()
        assert row is not None
        return row


def _profile_input(field: str, value: str) -> tuple[str, str]:
    field = field.strip().casefold()
    field = _PROFILE_KEYS.get(field, field)
    if field not in _PROFILE_LABELS:
        raise VaultError("bad_argument", 422, "지원하지 않는 프로필 항목입니다.")
    value = value.strip()
    if not _valid_text(value, 256) or not value.isprintable():
        raise VaultError("bad_argument", 422, "프로필 값은 1~256자의 한 줄로 입력하세요.")
    if field == "age":
        number = re.fullmatch(r"(?:만\s*)?([0-9]{1,3})(?:\s*[살세])?", value)
        if number is None or int(number[1]) > 130:
            raise VaultError("bad_argument", 422, "나이는 0~130 사이의 정수로 입력하세요.")
        value = str(int(number[1]))
    return field, value


async def write_profile(
    pool: AsyncConnectionPool, key: bytes, user_id: str, field: str, value: str, *, update: bool
) -> dict:
    field, value = _profile_input(field, value)
    values = {field: value}
    # Profile rows use the canonical field as their unique key and AES-GCM context.
    async with pool.connection() as conn:
        if update:
            cursor = await conn.execute(
                """SELECT id, sealed FROM vault.items
                   WHERE user_id = %s AND kind = 'profile' AND site = %s FOR UPDATE""",
                (user_id, field),
            )
        else:
            cursor = await conn.execute(
                """INSERT INTO vault.items
                       (user_id, kind, site, label, fields, sealed, updated_at)
                   VALUES (%s, 'profile', %s, %s, %s, %s, now())
                   ON CONFLICT ON CONSTRAINT items_user_site_kind
                   DO UPDATE SET sealed = vault.items.sealed
                   RETURNING id, sealed""",
                (user_id, field, _PROFILE_LABELS[field], [field],
                 secret.seal(key, user_id, "profile", field, values)),
            )
        row = await cursor.fetchone()
        if row is None:
            raise VaultError("not_found", 404, "수정할 프로필 항목이 없습니다.")
        if secret.unseal(key, user_id, "profile", field, row["sealed"]) != values:
            if not update:
                raise VaultError("already_exists", 409, "이미 저장된 항목입니다. 정정하려면 수정 도구를 사용하세요.")
            await conn.execute(
                """UPDATE vault.items SET sealed = %s, updated_at = now()
                   WHERE id = %s AND user_id = %s""",
                (secret.seal(key, user_id, "profile", field, values), row["id"], user_id),
            )
    return {"id": db.item_ref(row["id"]), "field": field}


async def delete_item(pool: AsyncConnectionPool, user_id: str, item_id: str) -> None:
    number = db.parse_item_ref(item_id)
    if number is not None:
        async with pool.connection() as conn:
            cursor = await conn.execute(
                "DELETE FROM vault.items WHERE user_id = %s AND id = %s",
                (user_id, number),
            )
            if cursor.rowcount:
                return
    raise VaultError("not_found", 404, "해당 항목을 찾을 수 없습니다.")


def to_public(row: dict) -> dict:
    return {
        "id": db.item_ref(row["id"]),
        "site": "" if row["kind"] == "profile" else row["site"],
        "kind": row["kind"],
        "label": row["label"],
        "fields": row["fields"],
        "hint": row["hint"],
        "updated_at": format_at(row["updated_at"]),
    }


async def put_profile(
    pool: AsyncConnectionPool, key: bytes, user_id: str, field: str, value: object
) -> None:
    if field not in _ONBOARDING_FIELDS:
        raise VaultError("bad_argument", 422, "지원하지 않는 프로필 항목입니다.")
    label, max_length = _ONBOARDING_FIELDS[field]
    if not isinstance(value, str) or not value.isprintable():
        raise VaultError("bad_argument", 422, "프로필 값을 한 줄로 입력해 주세요.")
    value = value.strip()
    if not 1 <= len(value) <= max_length:
        raise VaultError("bad_argument", 422, "프로필 값의 길이를 확인해 주세요.")
    if field == "age":
        if not re.fullmatch(r"[0-9]{1,3}", value) or int(value) > 130:
            raise VaultError("bad_argument", 422, "나이는 0~130 사이의 정수로 입력해 주세요.")
        value = str(int(value))
    await _put_item(pool, key, user_id, field, "profile", label, {field: value}, [field], None)
