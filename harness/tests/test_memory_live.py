import os
from datetime import datetime
from pathlib import Path

import pytest

import harness.store
from harness.adapters.memory import OpenAIEmbedder, PgvectorMemory
from harness.config import Settings
from harness.domain import KST

MIGRATION = Path(harness.store.__file__).with_name("migrations").joinpath("002_memory.sql").read_text()

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not os.environ.get("OPENAI_API_KEY"), reason="no OPENAI_API_KEY"),
]


async def test_live_search_is_per_user(pool) -> None:
    async with pool.acquire() as connection:
        await connection.execute("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public")
        await connection.execute(MIGRATION)
    memory = PgvectorMemory(pool, OpenAIEmbedder(Settings.model_validate({
        "database_url": "unused", "llm_provider": "scripted",
        **{name: os.environ[env] for name, env in (("embed_model", "HARNESS_EMBED_MODEL"), ("embed_dims", "HARNESS_EMBED_DIMS")) if env in os.environ},
    })))
    when = datetime(2026, 11, 28, 12, 0, tzinfo=KST)
    phrase = "My locker code at the gym is 4417"
    saved = await memory.add("u_1", phrase, when, when, "t_1", "live-1")

    own = await memory.search("u_1", "what is my gym locker code", 5)
    other = await memory.search("u_2", phrase, 5)

    assert [item.memory_id for item in own] == [saved.memory_id]
    assert other == []
