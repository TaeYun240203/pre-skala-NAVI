import re

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool


def create_pool(database_url: str) -> AsyncConnectionPool:
    return AsyncConnectionPool(
        database_url,
        open=False,
        min_size=1,
        max_size=5,
        kwargs={"row_factory": dict_row},
        check=AsyncConnectionPool.check_connection,
    )


async def init_schema(pool: AsyncConnectionPool) -> None:
    async with pool.connection() as conn:
        schema = await conn.execute(
            "SELECT 1 FROM pg_namespace WHERE nspname = 'vault'"
        )
        if await schema.fetchone() is None:
            await conn.execute("CREATE SCHEMA IF NOT EXISTS vault")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS vault.items (
                id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                user_id text NOT NULL,
                kind text NOT NULL,
                site text NOT NULL,
                label text NOT NULL,
                fields text[] NOT NULL,
                hint text,
                sealed bytea NOT NULL,
                updated_at timestamptz NOT NULL,
                CONSTRAINT items_user_site_kind UNIQUE (user_id, site, kind)
            )
        """)


def item_ref(number: int) -> str:
    return f"v_{number}"


def parse_item_ref(value: object) -> int | None:
    if isinstance(value, str) and re.fullmatch(r"v_[1-9][0-9]{0,17}", value):
        return int(value[2:])
    return None
