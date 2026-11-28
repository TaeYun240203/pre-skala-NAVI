from psycopg.types.json import Jsonb

from app.timeutil import format_at, now, parse_at

MAX_TEXT = 2000
MAX_BUTTONS = 4
MAX_BUTTON_TEXT = 20
MAX_CLIENT_ID = 64
MAX_DEDUPE_KEY = 100
APP_KEY_PREFIX = "app:"
KINDS = ("reply", "proactive")
NOTIFIES = ("alert", "silent")
PANELS = ("stock", "monitor", "location")

APP_FIELDS = ("id", "role", "kind", "source", "reply_to", "text", "buttons", "notify", "panel", "at")
TOOL_FIELDS = ("id", "role", "kind", "source", "reply_to", "text", "at")

INSERT = """
INSERT INTO chat.messages
    (user_id, id, role, kind, source, reply_to, text, buttons, notify, panel, trigger_id, dedupe_key, at)
VALUES (
    %(user_id)s,
    (SELECT COALESCE(MAX(id), 0) + 1 FROM chat.messages WHERE user_id = %(user_id)s),
    %(role)s, %(kind)s, %(source)s, %(reply_to)s, %(text)s, %(buttons)s,
    %(notify)s, %(panel)s, %(trigger_id)s, %(dedupe_key)s, %(at)s
)
RETURNING *
"""


class RuleError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _has_nul(value: str | None) -> bool:
    return value is not None and "\x00" in value


def _is_blank(value: str | None) -> bool:
    return value is None or not value.strip()


def _check_text(text: str | None) -> None:
    if _is_blank(text):
        raise RuleError("empty_text", "보낼 글이 비어 있다")
    if len(text) > MAX_TEXT:
        raise RuleError("text_too_long", f"글은 {MAX_TEXT}자를 넘을 수 없다")


async def _lock(conn, user_id: str) -> None:
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (user_id,))


async def _find_by_key(conn, user_id: str, key: str) -> dict | None:
    cur = await conn.execute(
        "SELECT * FROM chat.messages WHERE user_id = %s AND dedupe_key = %s",
        (user_id, key),
    )
    return await cur.fetchone()


async def _check_button(conn, user_id: str, reply_to: int, text: str) -> None:
    cur = await conn.execute(
        "SELECT id, buttons FROM chat.messages WHERE user_id = %s AND role = 'agent' AND id = %s",
        (user_id, reply_to),
    )
    proposal = await cur.fetchone()
    if proposal is None:
        raise RuleError("button_dead", "그 유저의 비서 메시지가 아니다")
    if text not in proposal["buttons"]:
        raise RuleError("button_dead", "그 메시지에 없는 버튼이다")
    cur = await conn.execute(
        "SELECT 1 FROM chat.messages WHERE user_id = %s AND role = 'user' AND reply_to = %s",
        (user_id, reply_to),
    )
    if await cur.fetchone() is not None:
        raise RuleError("button_dead", "이미 누른 버튼이다")


async def _insert(conn, **values) -> dict:
    values["buttons"] = Jsonb(values["buttons"])
    values["at"] = now()
    cur = await conn.execute(INSERT, values)
    return await cur.fetchone()


def _same_send(existing: dict, text: str) -> tuple[dict, bool]:
    if existing["text"] != text:
        raise RuleError("dedupe_conflict", "같은 키로 다른 글이 왔다")
    return existing, False


async def store_user_message(
    pool, user_id: str, text: str | None, client_id: str | None, reply_to: int | None
) -> tuple[dict, bool]:
    if _has_nul(text):
        raise RuleError("bad_argument", "글에 널 문자를 넣을 수 없다")
    _check_text(text)
    if not client_id or len(client_id) > MAX_CLIENT_ID or _has_nul(client_id):
        raise RuleError("bad_argument", f"client_id는 1자에서 {MAX_CLIENT_ID}자의 글이어야 한다")
    key = APP_KEY_PREFIX + client_id
    async with pool.connection() as conn:
        await _lock(conn, user_id)
        existing = await _find_by_key(conn, user_id, key)
        if existing is not None:
            return _same_send(existing, text)
        if reply_to is not None:
            await _check_button(conn, user_id, reply_to, text)
        row = await _insert(
            conn,
            user_id=user_id,
            role="user",
            kind=None,
            source="button" if reply_to is not None else "typed",
            reply_to=reply_to,
            text=text,
            buttons=[],
            notify=None,
            panel=None,
            trigger_id=None,
            dedupe_key=key,
        )
        return row, True


async def store_agent_message(
    pool,
    user_id: str,
    text: str | None,
    buttons: list[str] | None,
    kind: str | None,
    notify: str | None,
    dedupe_key: str | None,
    trigger_id: str | None,
    panel: str | None = None,
) -> tuple[dict, bool]:
    buttons = [] if buttons is None else buttons
    if any(_has_nul(value) for value in (text, dedupe_key, trigger_id, *buttons)):
        raise RuleError("bad_argument", "글, 버튼, 키에 널 문자를 넣을 수 없다")
    _check_text(text)
    if len(buttons) > MAX_BUTTONS:
        raise RuleError("bad_buttons", f"버튼은 {MAX_BUTTONS}개까지다")
    if any(_is_blank(label) or len(label) > MAX_BUTTON_TEXT for label in buttons):
        raise RuleError("bad_buttons", f"버튼 글은 1자에서 {MAX_BUTTON_TEXT}자이고 공백뿐이면 안 된다")
    if kind is not None and kind not in KINDS:
        raise RuleError("bad_argument", "kind는 reply나 proactive다")
    if notify is not None and notify not in NOTIFIES:
        raise RuleError("bad_argument", "notify는 alert나 silent다")
    if panel is not None and panel not in PANELS:
        raise RuleError("bad_argument", "panel은 stock, monitor, location 중 하나다")
    if dedupe_key is not None and (
        not dedupe_key or len(dedupe_key) > MAX_DEDUPE_KEY or dedupe_key.startswith(APP_KEY_PREFIX)
    ):
        raise RuleError(
            "bad_argument",
            f"dedupe_key는 1자에서 {MAX_DEDUPE_KEY}자이고 {APP_KEY_PREFIX}로 시작하면 안 된다",
        )
    async with pool.connection() as conn:
        await _lock(conn, user_id)
        if dedupe_key is not None:
            existing = await _find_by_key(conn, user_id, dedupe_key)
            if existing is not None:
                return _same_send(existing, text)
        row = await _insert(
            conn,
            user_id=user_id,
            role="agent",
            kind=kind or "reply",
            source=None,
            reply_to=None,
            text=text,
            buttons=buttons,
            notify=notify or "alert",
            panel=panel,
            trigger_id=trigger_id,
            dedupe_key=dedupe_key,
        )
        return row, True


def _clamp(limit: int | None, default: int) -> int:
    return min(max(default if limit is None else limit, 1), 100)


async def list_messages(
    pool, user_id: str, limit: int | None, before: int | None, after: int | None
) -> list[dict]:
    limit = _clamp(limit, 50)
    async with pool.connection() as conn:
        if after is not None:
            cur = await conn.execute(
                "SELECT * FROM chat.messages WHERE user_id = %s AND id > %s ORDER BY id LIMIT %s",
                (user_id, after, limit),
            )
            return await cur.fetchall()
        if before is not None:
            cur = await conn.execute(
                "SELECT * FROM chat.messages WHERE user_id = %s AND id < %s "
                "ORDER BY id DESC LIMIT %s",
                (user_id, before, limit),
            )
        else:
            cur = await conn.execute(
                "SELECT * FROM chat.messages WHERE user_id = %s ORDER BY id DESC LIMIT %s",
                (user_id, limit),
            )
        return list(reversed(await cur.fetchall()))


def _parse_bound(value: str | None, name: str):
    if value is None:
        return None
    try:
        return parse_at(value)
    except ValueError:
        raise RuleError("bad_argument", f"{name}는 시간대가 붙은 ISO 8601 시각이어야 한다") from None


async def search_messages(
    pool,
    user_id: str,
    limit: int | None,
    before: int | None,
    query: str | None,
    kind: str | None,
    from_at: str | None,
    to_at: str | None,
) -> list[dict]:
    limit = _clamp(limit, 20)
    if kind is not None and kind not in KINDS:
        raise RuleError("bad_argument", "kind는 proactive나 reply다")
    start = _parse_bound(from_at, "from_at")
    end = _parse_bound(to_at, "to_at")
    if query == "":
        query = None
    if _has_nul(query):
        return []
    conditions = ["user_id = %s"]
    params: list = [user_id]
    for condition, value in (
        ("id < %s", before),
        ("strpos(lower(text), lower(%s)) > 0", query),
        ("kind = %s", kind),
        ("at >= %s", start),
        ("at < %s", end),
    ):
        if value is not None:
            conditions.append(condition)
            params.append(value)
    sql = (
        "SELECT * FROM chat.messages WHERE "
        + " AND ".join(conditions)
        + " ORDER BY id DESC LIMIT %s"
    )
    params.append(limit)
    async with pool.connection() as conn:
        cur = await conn.execute(sql, params)
        return list(reversed(await cur.fetchall()))


async def last_id(pool, user_id: str) -> int:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT COALESCE(MAX(id), 0) AS last_id FROM chat.messages WHERE user_id = %s",
            (user_id,),
        )
        return (await cur.fetchone())["last_id"]


# 유저 한 명의 기록을 지우는 순서(참조하는 쪽부터). 하네스와 AOM의 표는 같은 DB에 있을 때만 지운다
RESET_ELSEWHERE = (
    ("harness.run_steps", "run_id IN (SELECT run_id FROM harness.runs WHERE user_id = %(user_id)s)"),
    ("harness.tool_effects", "run_id IN (SELECT run_id FROM harness.runs WHERE user_id = %(user_id)s)"),
    ("harness.runs", "user_id = %(user_id)s"),
    ("harness.triggers", "user_id = %(user_id)s"),
    ("harness.outbox", "user_id = %(user_id)s"),
    ("harness.schedules", "user_id = %(user_id)s"),
    ("harness.memory", "user_id = %(user_id)s"),
    ("aom.events", "user_id = %(user_id)s"),
    ("aom.transcripts", "user_id = %(user_id)s"),
    ("aom.locations", "user_id = %(user_id)s"),
    ("aom.sessions", "user_id = %(user_id)s"),
)
RESET_MARK = "여기서부터 새 대화입니다. 이전 대화와 기억, 알람을 지웠습니다."
CLEAR_MARK = "여기서부터 새 대화입니다. 이전 대화를 지웠습니다."


async def _delete_chat(conn, user_id: str, kind: str, mark: str) -> tuple[int, dict | None]:
    """앱은 마지막으로 받은 id 뒤만 읽는다. 지운 뒤 id가 1부터 다시 나오면 앱이 새 글을 놓치므로,
    지운 자리 다음 id에 표시 글 하나를 남겨 id가 이어지게 한다.
    """
    cur = await conn.execute(
        "SELECT COALESCE(MAX(id), 0) AS last_id FROM chat.messages WHERE user_id = %s",
        (user_id,),
    )
    last = (await cur.fetchone())["last_id"]
    cur = await conn.execute("DELETE FROM chat.messages WHERE user_id = %s", (user_id,))
    count = cur.rowcount
    if not last:
        return count, None
    cur = await conn.execute(
        "INSERT INTO chat.messages (user_id, id, role, kind, text, notify, at) "
        "VALUES (%s, %s, 'agent', %s, %s, 'silent', %s) RETURNING *",
        (user_id, last + 1, kind, mark, now()),
    )
    return count, await cur.fetchone()


async def clear_messages(pool, user_id: str) -> tuple[int, dict | None]:
    """그 유저의 채팅만 지운다. 표시 글의 kind가 clear라서 다른 기기의 앱도 그 앞의 글을 버린다."""
    async with pool.connection() as conn:
        await _lock(conn, user_id)
        return await _delete_chat(conn, user_id, "clear", CLEAR_MARK)


async def reset_user(pool, user_id: str) -> tuple[dict, dict | None]:
    """리허설을 되풀이할 수 있게 그 유저의 대화, 기억, 알람, AOM 기록을 지운다."""
    deleted = {}
    async with pool.connection() as conn:
        await _lock(conn, user_id)
        for table, where in RESET_ELSEWHERE:
            cur = await conn.execute("SELECT to_regclass(%s) IS NOT NULL AS found", (table,))
            if (await cur.fetchone())["found"]:
                cur = await conn.execute(f"DELETE FROM {table} WHERE {where}", {"user_id": user_id})
                deleted[table] = cur.rowcount
        deleted["chat.messages"], row = await _delete_chat(conn, user_id, "reply", RESET_MARK)
        return deleted, row


def _pick(row: dict, fields: tuple[str, ...]) -> dict:
    picked = {field: row[field] for field in fields}
    picked["at"] = format_at(row["at"])
    return picked


def to_app_json(row: dict) -> dict:
    return _pick(row, APP_FIELDS)


def to_tool_json(row: dict) -> dict:
    return _pick(row, TOOL_FIELDS)
