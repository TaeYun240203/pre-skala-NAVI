import logging
import re
from datetime import datetime
from itertools import count

from psycopg_pool import AsyncConnectionPool

from . import db, secret, sites, state
from .errors import VaultError

logger = logging.getLogger(__name__)

_PLACEHOLDER = re.compile(
    r"\{\{vault:(v_[0-9]{1,18})\."
    r"(username|password|totp|payment_password|card_number|card_expiry|card_cvc|card_holder)\}\}"
)
_browse_numbers = count(1)
running_browses: dict[int, tuple[str, frozenset[str]]] = {}


def open_browse(user_id: str, placeholders: list[str]) -> int:
    number = next(_browse_numbers)
    running_browses[number] = (user_id, frozenset(placeholders))
    return number


def close_browse(number: int) -> None:
    running_browses.pop(number, None)


def _parse_placeholder(value: object) -> tuple[int, str] | None:
    match = _PLACEHOLDER.fullmatch(value) if isinstance(value, str) else None
    if match:
        item_id = db.parse_item_ref(match[1])
        if item_id is not None:
            return item_id, match[2]
    return None


def _stored_field(field: str) -> str:
    return "totp_seed" if field == "totp" else field


def _placeholders(item_ref: str, fields: list[str]) -> dict[str, str]:
    names = ("totp" if field == "totp_seed" else field for field in fields)
    return {field: f"{{{{vault:{item_ref}.{field}}}}}" for field in names}


async def _metadata(pool: AsyncConnectionPool, user_id: str) -> list[dict]:
    async with pool.connection() as conn:
        cursor = await conn.execute(
            """
            SELECT id, label, kind, site, fields FROM vault.items
            WHERE user_id = %s AND kind IN ('login', 'card') ORDER BY updated_at DESC, id DESC
            """,
            (user_id,),
        )
        return await cursor.fetchall()


async def sites_for_tools(pool: AsyncConnectionPool, user_id: str) -> list[dict]:
    items = []
    for row in await _metadata(pool, user_id):
        item_ref = db.item_ref(row["id"])
        items.append(
            {
                "id": item_ref,
                "label": row["label"],
                "kind": row["kind"],
                "site": row["site"],
                "placeholders": _placeholders(item_ref, row["fields"]),
            }
        )
    return items


async def placeholders_for_site(
    pool: AsyncConnectionPool, user_id: str, origin: str
) -> list[str]:
    return [
        placeholder
        for row in await _metadata(pool, user_id)
        if sites.matches(row["site"], origin)
        for placeholder in _placeholders(db.item_ref(row["id"]), row["fields"]).values()
    ]


def log_resolve(
    user_id: str | None, origin: object, placeholders: object, status_code: int
) -> None:
    try:
        normalized = sites.to_origin(origin, False)
    except sites.SiteError:
        normalized = "invalid"
    refs = []
    if isinstance(placeholders, list):
        for value in placeholders[:21]:
            parsed = _parse_placeholder(value)
            if parsed is not None:
                item_id, field = parsed
                refs.append(f"{db.item_ref(item_id)}.{field}")
    logger.log(
        logging.INFO if status_code == 200 else logging.WARNING,
        "resolve user_id=%r origin=%r placeholders=%s status=%d",
        user_id,
        normalized,
        refs,
        status_code,
    )


async def resolve(
    pool: AsyncConnectionPool,
    user_id: str,
    origin: object,
    placeholders: object,
    now: datetime,
) -> dict[str, str]:
    try:
        origin = sites.to_origin(origin, False)
    except sites.SiteError:
        raise VaultError(
            "bad_argument", 422, "origin 주소 형식을 확인해 주세요."
        ) from None
    if not isinstance(placeholders, list) or not 1 <= len(placeholders) <= 20:
        raise VaultError(
            "bad_argument", 422, "자리표시자를 1개에서 20개까지 보내 주세요."
        )

    requested = []
    for index, placeholder in enumerate(placeholders, start=1):
        parsed = _parse_placeholder(placeholder)
        if parsed is None:
            raise VaultError(
                "bad_argument", 422, f"{index}번째 자리표시자 형식이 올바르지 않습니다."
            )
        item_id, field = parsed
        requested.append((placeholder, item_id, field))

    async with pool.connection() as conn:
        cursor = await conn.execute(
            """
            SELECT id, kind, site, fields, sealed FROM vault.items
            WHERE user_id = %s AND kind IN ('login', 'card') AND id = ANY(%s)
            """,
            (user_id, list({item_id for _, item_id, _ in requested})),
        )
        rows = {row["id"]: row for row in await cursor.fetchall()}

    for placeholder, item_id, _ in requested:
        if item_id not in rows:
            raise VaultError(
                "unknown_item", 404, f"{placeholder}의 항목을 찾을 수 없습니다."
            )
    for placeholder, item_id, _ in requested:
        if not sites.matches(rows[item_id]["site"], origin) or not any(
            owner == user_id and placeholder in allowed
            for owner, allowed in running_browses.values()
        ):
            raise VaultError(
                "site_mismatch", 403, f"{placeholder}를 이 요청에 사용할 수 없습니다."
            )
    for placeholder, item_id, field in requested:
        if _stored_field(field) not in rows[item_id]["fields"]:
            raise VaultError(
                "no_value", 404, f"{placeholder}에 해당하는 값이 없습니다."
            )

    values = {}
    decrypted = {}
    for placeholder, item_id, field in requested:
        if placeholder in values:
            continue
        try:
            if item_id not in decrypted:
                row = rows[item_id]
                decrypted[item_id] = secret.unseal(
                    state.settings.vault_key,
                    user_id,
                    row["kind"],
                    row["site"],
                    row["sealed"],
                )
            value = decrypted[item_id][_stored_field(field)]
            if field == "totp":
                value = secret.totp_code(value, now.timestamp())
        except ValueError, TypeError, KeyError:
            item_ref = db.item_ref(item_id)
            logger.warning("저장된 항목을 읽지 못했습니다. id=%s", item_ref)
            raise VaultError(
                "internal", 500, f"{item_ref} 항목을 읽지 못했습니다."
            ) from None
        values[placeholder] = value
    return values
