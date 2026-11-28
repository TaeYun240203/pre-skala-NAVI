from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS chat.messages (
    user_id text NOT NULL,
    id integer NOT NULL,
    role text NOT NULL,
    kind text,
    source text,
    reply_to integer,
    text text NOT NULL,
    buttons jsonb NOT NULL DEFAULT '[]'::jsonb,
    notify text,
    trigger_id text,
    dedupe_key text,
    at timestamptz NOT NULL,
    PRIMARY KEY (user_id, id)
)
"""

ADD_PANEL = "ALTER TABLE chat.messages ADD COLUMN IF NOT EXISTS panel text"

CREATE_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS messages_user_dedupe_key
    ON chat.messages (user_id, dedupe_key)
    WHERE dedupe_key IS NOT NULL
"""


def create_pool(conninfo: str) -> AsyncConnectionPool:
    return AsyncConnectionPool(
        conninfo,
        open=False,
        min_size=1,
        max_size=5,
        kwargs={"row_factory": dict_row},
    )


async def init_schema(pool: AsyncConnectionPool) -> None:
    async with pool.connection() as conn:
        cur = await conn.execute("SELECT 1 FROM pg_namespace WHERE nspname = 'chat'")
        if await cur.fetchone() is None:
            await conn.execute("CREATE SCHEMA chat")
        await conn.execute(CREATE_TABLE)
        await conn.execute(ADD_PANEL)
        await conn.execute(CREATE_INDEX)
