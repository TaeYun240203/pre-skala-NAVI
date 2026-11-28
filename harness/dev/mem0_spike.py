"""mem0 OSS + pgvector spike (plan todo 16). Prints `SPIKE: PASS|FAIL <reason>`; exit 0 only on PASS.

PASS needs: (a) every mem0 table in schema `harness`, (b) no schema, table or extension created outside
`harness` versus a before-snapshot, (c) search is per user, (d) metadata when_start, when_end,
trigger_id, idem round-trip. Usage: `.venv/bin/python dev/mem0_spike.py [database_url]`.
"""

import asyncio
import importlib.util
import os
import sys
import tempfile
from urllib.parse import unquote, urlsplit, urlunsplit

import asyncpg

DEFAULT_URL = "postgresql://postgres:postgres@localhost:5434/hb_l16_spike"
COLLECTION = "harness_memory"
PUBLIC_ONLY = "table_schema = 'public'"
SNAPSHOT = {
    "schemas": "SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg_%' AND nspname <> 'information_schema'",
    "tables": "SELECT schemaname || '.' || tablename FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema')",
    "extensions": "SELECT e.extname || '@' || n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace",
}


def static_findings() -> list[str]:
    spec = importlib.util.find_spec("mem0")
    if spec is None:
        return ["mem0 not installed"]
    path = os.path.join(os.path.dirname(spec.origin), "vector_stores", "pgvector.py")
    source = open(path, encoding="utf-8").read()
    return [
        f"source: {path}",
        f"runs CREATE EXTENSION itself: {'CREATE EXTENSION IF NOT EXISTS vector' in source}",
        f"table name is an unqualified identifier (lands in first search_path schema): {'sql.Identifier(self.collection_name)' in source}",
        f"list_cols/col_info hard-code table_schema = 'public': {source.count(PUBLIC_ONLY)} places",
        f"psycopg (3) importable: {importlib.util.find_spec('psycopg') is not None}",
        f"psycopg2 importable: {importlib.util.find_spec('psycopg2') is not None}",
    ]


async def snapshot(connection: asyncpg.Connection) -> dict[str, set[str]]:
    return {name: {row[0] for row in await connection.fetch(query)} for name, query in SNAPSHOT.items()}


async def ensure_database(url: str) -> None:
    parsed = urlsplit(url)
    name = unquote(parsed.path.removeprefix("/"))
    maintenance = await asyncpg.connect(urlunsplit(parsed._replace(path="/postgres")), timeout=5)
    try:
        if not await maintenance.fetchval("SELECT 1 FROM pg_database WHERE datname=$1", name):
            await maintenance.execute('CREATE DATABASE "' + name.replace('"', '""') + '"')
    finally:
        await maintenance.close()


async def run(url: str) -> str:
    from mem0 import AsyncMemory

    await ensure_database(url)
    connection = await asyncpg.connect(url, timeout=5)
    try:
        await connection.execute("CREATE SCHEMA IF NOT EXISTS harness")
        before = await snapshot(connection)
        dims = int(os.environ.get("HARNESS_EMBED_DIMS", "1536"))
        separator = "&" if "?" in url else "?"
        memory = AsyncMemory.from_config({
            "vector_store": {"provider": "pgvector", "config": {
                "connection_string": url + separator + "options=-csearch_path%3Dharness,public",
                "collection_name": COLLECTION, "embedding_model_dims": dims,
            }},
            "embedder": {"provider": "openai", "config": {
                "model": os.environ.get("HARNESS_EMBED_MODEL", "text-embedding-3-small"), "embedding_dims": dims,
            }},
            "history_db_path": os.path.join(tempfile.mkdtemp(), "history.db"),
        })
        phrase = "spike phrase: my locker code is 4417"
        for user in ("u_1", "u_2"):
            await memory.add(
                [{"role": "user", "content": phrase}], user_id=user, infer=False,
                metadata={"when_start": "2026-11-28T12:00:00.000+09:00", "when_end": "2026-11-28T12:00:01.000+09:00",
                          "trigger_id": f"t_{user}", "idem": f"idem-{user}"},
            )
        found = await memory.search(phrase, filters={"user_id": "u_1"}, top_k=10)
        after = await snapshot(connection)
    finally:
        await connection.close()

    results = found.get("results", found) if isinstance(found, dict) else found
    new = {name: after[name] - before[name] for name in after}
    print("new objects:", new)
    print("search as u_1:", results)
    mem0_tables = {table for table in after["tables"] if COLLECTION in table or "mem0" in table}
    failures = []
    if not mem0_tables or any(not table.startswith("harness.") for table in mem0_tables):
        failures.append(f"(a) mem0 tables {sorted(mem0_tables)}")
    outside = sorted(item for items in new.values() for item in items if not item.startswith("harness") and "@harness" not in item)
    if outside:
        failures.append(f"(b) created outside harness: {outside}")
    users = {item.get("user_id") for item in results}
    if users != {"u_1"}:
        failures.append(f"(c) search as u_1 returned users {users}")
    keys = {"when_start", "when_end", "trigger_id", "idem"}
    if not results or any(not keys <= set(item.get("metadata") or {}) for item in results):
        failures.append("(d) metadata did not round-trip")
    return "SPIKE: PASS" if not failures else "SPIKE: FAIL " + "; ".join(failures)


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("HARNESS_SPIKE_DATABASE_URL", DEFAULT_URL)
    for line in static_findings():
        print(line)
    if not os.environ.get("OPENAI_API_KEY"):
        verdict = "SPIKE: FAIL no OPENAI_API_KEY (mem0 embedder cannot run)"
    elif importlib.util.find_spec("psycopg") is None and importlib.util.find_spec("psycopg2") is None:
        verdict = "SPIKE: FAIL neither psycopg nor psycopg2 installed (mem0 pgvector store cannot import)"
    else:
        verdict = asyncio.run(run(url))
    print(verdict)
    return 0 if verdict == "SPIKE: PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
