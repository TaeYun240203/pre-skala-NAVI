"""Run with .venv/bin/python dev/live_smoke.py --provider openai|anthropic.

One real model turn against the in-process fake chat (port 18911) and the local database
(HARNESS_DATABASE_URL or DATABASE_URL, default localhost:5434/harness_smoke). Prints
PASS, FAIL <reason> (exit 1) or SKIP no <KEY> (exit 0). Keys are never printed.
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import anyio
import asyncpg
import httpx2

from harness import store
from harness.adapters.llm import AnthropicLLM, OpenAILLM
from harness.adapters.mcp import McpServer
from harness.config import Settings
from harness.domain import KST, TRIGGER_BODY, TurnContext, format_time, source_key
from harness.fakes import chat_mcp
from harness.fakes.runtime import serve_app
from harness.tools import ToolRegistry
from harness.turn import make_run_turn

KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
ADAPTERS = {"openai": OpenAILLM, "anthropic": AnthropicLLM}
CHAT_PORT = 18911
USER = "u_1"
DEFAULT_DATABASE = "postgresql://postgres:postgres@localhost:5434/harness_smoke"


def redact(text: str, key: str) -> str:
    return re.sub(r"sk-[A-Za-z0-9_\-*]{3,}", "sk-***", text.replace(key, "***"))


def reason(failure: BaseException) -> str:
    while isinstance(failure, BaseExceptionGroup) and len(failure.exceptions) == 1:
        failure = failure.exceptions[0]
    return f"{type(failure).__name__}: {failure}"


async def ensure_database(url: str) -> None:
    parsed = urlsplit(url)
    name = unquote(parsed.path.removeprefix("/"))
    connection = await asyncpg.connect(urlunsplit(parsed._replace(path="/postgres")), timeout=5)
    try:
        if not await connection.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
            await connection.execute('CREATE DATABASE "' + name.replace('"', '""') + '"')
    finally:
        await connection.close()


async def smoke(provider: str) -> str:
    settings = Settings.from_env()
    llm = ADAPTERS[provider](settings)
    await ensure_database(settings.database_url)
    raw = {
        "type": "chat", "message_id": int(time.time() * 1000),
        "text": "Live smoke test: please greet me with one short chat message.",
        "at": format_time(datetime.now(KST)),
    }
    body = TRIGGER_BODY.validate_json(json.dumps(raw))
    async with asyncpg.create_pool(settings.database_url, min_size=1, max_size=2, timeout=5) as pool:
        async with pool.acquire() as connection:
            await store.migrate(connection)
            trigger_id, _ = await store.admit_trigger(connection, USER, body.type, source_key(body), raw)
            run_id = await store.open_run(connection, USER, [trigger_id])
        ctx = TurnContext(user_id=USER, run_id=run_id, anchor_trigger_id=trigger_id, trigger_ids=(trigger_id,), triggers=(body,))
        async with serve_app(chat_mcp.create_app(), port=CHAT_PORT) as base:
            run_turn = make_run_turn(
                pool=pool, registry=ToolRegistry(), llm=llm,
                servers=[McpServer("chat", base + "/chat/mcp", timeout_s=30)], settings=settings,
            )
            outcome = error = None
            try:
                outcome = await run_turn(ctx)
            except Exception as failure:
                error = reason(failure)
            async with httpx2.AsyncClient(base_url=base, trust_env=False, timeout=5) as http:
                messages = (await http.get("/_test/messages", params={"user_id": USER})).json()["messages"]
        async with pool.acquire() as connection:
            await store.finish_run(connection, USER, run_id, "error" if error else outcome, error=error)
    if error:
        return f"FAIL {error}"
    stored = [message for message in messages if message["role"] == "agent" and message["text"].strip()]
    if outcome != "replied" or not stored:
        return f"FAIL outcome {outcome} with {len(stored)} agent messages stored in the fake chat"
    return "PASS"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--provider", choices=sorted(KEYS), required=True)
    provider = parser.parse_args().provider
    key = os.environ.get(KEYS[provider], "")
    if not key:
        print(f"SKIP no {KEYS[provider]}")
        return 0
    os.environ["HARNESS_LLM_PROVIDER"] = provider
    if not os.environ.get("HARNESS_DATABASE_URL") and not os.environ.get("DATABASE_URL"):
        os.environ["HARNESS_DATABASE_URL"] = DEFAULT_DATABASE
    try:
        result = anyio.run(smoke, provider)
    except Exception as failure:
        result = f"FAIL {reason(failure)}"
    print(redact(result, key))
    return 0 if result == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
