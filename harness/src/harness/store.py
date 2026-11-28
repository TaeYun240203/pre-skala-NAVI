"""Connection-scoped persistence; callers own outer transactions.

Rows retain asyncpg's default JSON strings. Effect and step getters decode JSON.
Explicit column arguments keep transaction callers independent of API models.
"""

import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import asyncpg
from pydantic import JsonValue


class InvalidRunMembers(ValueError):
    """The requested batch is empty or includes unavailable triggers."""


async def migrate(connection: asyncpg.Connection) -> None:
    """Apply every `migrations/*.sql` in name order in one transaction; each file is idempotent."""
    async with connection.transaction():
        for path in sorted(Path(__file__).with_name("migrations").glob("*.sql")):
            await connection.execute(path.read_text())


async def admit_trigger(connection: asyncpg.Connection, user_id: str, type: str, source_key: str, body: JsonValue) -> tuple[str, bool]:
    trigger_id = await connection.fetchval(
        """INSERT INTO harness.triggers (user_id, type, source_key, body)
           VALUES ($1, $2, $3, $4::jsonb)
           ON CONFLICT (user_id, type, source_key) DO NOTHING RETURNING trigger_id""",
        user_id, type, source_key, json.dumps(body),
    )
    if trigger_id is not None:
        return trigger_id, False
    return await connection.fetchval(
        "SELECT trigger_id FROM harness.triggers WHERE user_id=$1 AND type=$2 AND source_key=$3",
        user_id, type, source_key,
    ), True


async def pending_triggers(connection: asyncpg.Connection, user_id: str) -> list[asyncpg.Record]:
    return await connection.fetch(
        """SELECT * FROM harness.triggers WHERE user_id=$1 AND outcome IS NULL
           ORDER BY received_at, substring(trigger_id FROM 3)::bigint""", user_id,
    )


async def users_with_pending_triggers(connection: asyncpg.Connection) -> list[str]:
    rows = await connection.fetch(
        "SELECT DISTINCT user_id FROM harness.triggers WHERE outcome IS NULL ORDER BY user_id"
    )
    return [row["user_id"] for row in rows]


async def open_run(connection: asyncpg.Connection, user_id: str, trigger_ids: Sequence[str], *, model: str | None = None) -> str:
    async with connection.transaction():
        members = await connection.fetch(
            """SELECT trigger_id FROM harness.triggers WHERE user_id=$1
               AND trigger_id=ANY($2::text[]) AND outcome IS NULL AND run_id IS NULL FOR UPDATE""",
            user_id, trigger_ids,
        )
        if not trigger_ids or len(members) != len(trigger_ids):
            raise InvalidRunMembers(tuple(trigger_ids))
        run_id = await connection.fetchval(
            "INSERT INTO harness.runs (user_id, trigger_ids, model) VALUES ($1,$2,$3) RETURNING run_id",
            user_id, trigger_ids, model,
        )
        await connection.execute(
            "UPDATE harness.triggers SET run_id=$3 WHERE user_id=$1 AND trigger_id=ANY($2::text[])",
            user_id, trigger_ids, run_id,
        )
        return run_id


async def find_open_run(connection: asyncpg.Connection, user_id: str, run_id: str) -> asyncpg.Record | None:
    return await connection.fetchrow(
        "SELECT * FROM harness.runs WHERE user_id=$1 AND run_id=$2 AND ended_at IS NULL", user_id, run_id,
    )


async def finish_run(connection: asyncpg.Connection, user_id: str, run_id: str, outcome: str, *, model: str | None = None, tool_calls: JsonValue = None, tokens_in: int | None = None, tokens_out: int | None = None, error: str | None = None) -> bool:
    async with connection.transaction():
        row = await connection.fetchrow(
            """UPDATE harness.runs SET ended_at=now(), model=coalesce($3,model),
               tool_calls=coalesce($4::jsonb,tool_calls), tokens_in=coalesce($5,tokens_in),
               tokens_out=coalesce($6,tokens_out), error=$7
               WHERE user_id=$1 AND run_id=$2 RETURNING trigger_ids""",
            user_id, run_id, model, None if tool_calls is None else json.dumps(tool_calls), tokens_in, tokens_out, error,
        )
        if row is None:
            return False
        await connection.execute(
            "UPDATE harness.triggers SET outcome=$3 WHERE user_id=$1 AND trigger_id=ANY($2::text[])",
            user_id, row["trigger_ids"], outcome,
        )
        return True


async def add_outbox(connection: asyncpg.Connection, user_id: str, message_id: int, kind: str, trigger_id: str, text: str, at: datetime) -> None:
    await connection.execute(
        """INSERT INTO harness.outbox (user_id,message_id,kind,trigger_id,text,at)
           VALUES ($1,$2,$3,$4,$5,$6) ON CONFLICT (user_id,message_id) DO NOTHING""",
        user_id, message_id, kind, trigger_id, text, at,
    )


async def add_draft_offers(connection: asyncpg.Connection, user_id: str, message_id: int, draft_ids: Sequence[str]) -> None:
    await connection.execute(
        """INSERT INTO harness.draft_offers (user_id,message_id,draft_id)
           SELECT $1,$2,unnest($3::text[]) ON CONFLICT DO NOTHING""",
        user_id, message_id, draft_ids,
    )


async def has_draft_offer(connection: asyncpg.Connection, user_id: str, message_id: int, draft_id: str) -> bool:
    return await connection.fetchval(
        """SELECT EXISTS (SELECT 1 FROM harness.draft_offers
           WHERE user_id=$1 AND message_id=$2 AND draft_id=$3)""",
        user_id, message_id, draft_id,
    )


async def recent_proactive(connection: asyncpg.Connection, user_id: str, *, now: datetime | None = None) -> list[asyncpg.Record]:
    return await connection.fetch(
        """SELECT * FROM harness.outbox WHERE user_id=$1 AND kind='proactive'
           AND at >= coalesce($2::timestamptz,now()) - interval '24 hours'
           AND at <= coalesce($2::timestamptz,now()) ORDER BY at DESC,message_id DESC LIMIT 5""",
        user_id, now,
    )


async def answered_message(connection: asyncpg.Connection, user_id: str, reply_to: int | None, *, now: datetime) -> asyncpg.Record | None:
    """The message of ours a chat message answers: the one it replies to, else our last one in the 15 minutes before."""
    if reply_to is not None:
        return await connection.fetchrow("SELECT * FROM harness.outbox WHERE user_id=$1 AND message_id=$2", user_id, reply_to)
    return await connection.fetchrow(
        """SELECT * FROM harness.outbox WHERE user_id=$1 AND at <= $2 AND at >= $2 - interval '15 minutes'
           ORDER BY at DESC, message_id DESC LIMIT 1""",
        user_id, now,
    )


async def save_route(connection: asyncpg.Connection, user_id: str, at: datetime, route: dict) -> None:
    await connection.execute(
        """INSERT INTO harness.routes (user_id, at, route) VALUES ($1, $2, $3::jsonb)
           ON CONFLICT (user_id) DO UPDATE SET at = EXCLUDED.at, route = EXCLUDED.route""",
        user_id, at, json.dumps(route, ensure_ascii=False),
    )


async def latest_route(connection: asyncpg.Connection, user_id: str, *, since: datetime) -> dict | None:
    route = await connection.fetchval("SELECT route FROM harness.routes WHERE user_id=$1 AND at >= $2", user_id, since)
    return json.loads(route) if route is not None else None


async def latest_stock(connection: asyncpg.Connection, user_id: str) -> asyncpg.Record | None:
    return await connection.fetchrow(
        "SELECT code,name,seen_at FROM harness.stock_watches WHERE user_id=$1 ORDER BY seen_at DESC LIMIT 1", user_id,
    )


async def create_schedule(connection: asyncpg.Connection, user_id: str, title: str, task: str, repeat: str, next_at: datetime, *, created_from: int | None = None) -> asyncpg.Record:
    return await connection.fetchrow(
        """INSERT INTO harness.schedules (user_id,title,task,repeat,next_at,created_from)
           VALUES ($1,$2,$3,$4,$5,$6) RETURNING *""", user_id, title, task, repeat, next_at, created_from,
    )


async def get_schedule(connection: asyncpg.Connection, user_id: str, schedule_id: str) -> asyncpg.Record | None:
    return await connection.fetchrow(
        "SELECT * FROM harness.schedules WHERE user_id=$1 AND schedule_id=$2", user_id, schedule_id,
    )


async def list_schedules(connection: asyncpg.Connection, user_id: str) -> list[asyncpg.Record]:
    return await connection.fetch(
        "SELECT * FROM harness.schedules WHERE user_id=$1 ORDER BY next_at,substring(schedule_id FROM 3)::bigint", user_id,
    )


async def update_schedule(connection: asyncpg.Connection, user_id: str, schedule_id: str, *, enabled: bool | None = None, next_at: datetime | None = None, last_fired_at: datetime | None = None) -> asyncpg.Record | None:
    return await connection.fetchrow(
        """UPDATE harness.schedules SET enabled=coalesce($3,enabled), next_at=coalesce($4,next_at),
           last_fired_at=coalesce($5,last_fired_at) WHERE user_id=$1 AND schedule_id=$2 RETURNING *""",
        user_id, schedule_id, enabled, next_at, last_fired_at,
    )


async def delete_schedule(connection: asyncpg.Connection, user_id: str, schedule_id: str) -> bool:
    return await connection.fetchval(
        "DELETE FROM harness.schedules WHERE user_id=$1 AND schedule_id=$2 RETURNING schedule_id", user_id, schedule_id,
    ) is not None


async def get_effect(connection: asyncpg.Connection, user_id: str, run_id: str, tool: str, tool_seq: int) -> JsonValue:
    value = await connection.fetchval(
        """SELECT e.result FROM harness.tool_effects e JOIN harness.runs r USING (run_id)
           WHERE r.user_id=$1 AND e.run_id=$2 AND e.tool=$3 AND e.tool_seq=$4""", user_id, run_id, tool, tool_seq,
    )
    return None if value is None else json.loads(value)


async def put_effect(connection: asyncpg.Connection, user_id: str, run_id: str, tool: str, tool_seq: int, result: JsonValue) -> bool:
    return await connection.fetchval(
        """INSERT INTO harness.tool_effects (run_id,tool,tool_seq,result)
           SELECT run_id,$3,$4,$5::jsonb FROM harness.runs WHERE user_id=$1 AND run_id=$2
           ON CONFLICT (run_id,tool,tool_seq) DO NOTHING RETURNING true""",
        user_id, run_id, tool, tool_seq, json.dumps(result),
    ) is True


async def get_step(connection: asyncpg.Connection, user_id: str, run_id: str, step: int) -> JsonValue:
    value = await connection.fetchval(
        """SELECT s.reply FROM harness.run_steps s JOIN harness.runs r USING (run_id)
           WHERE r.user_id=$1 AND s.run_id=$2 AND s.step=$3""", user_id, run_id, step,
    )
    return None if value is None else json.loads(value)


async def put_step(connection: asyncpg.Connection, user_id: str, run_id: str, step: int, reply: JsonValue) -> bool:
    return await connection.fetchval(
        """INSERT INTO harness.run_steps (run_id,step,reply)
           SELECT run_id,$3,$4::jsonb FROM harness.runs WHERE user_id=$1 AND run_id=$2
           ON CONFLICT (run_id,step) DO NOTHING RETURNING true""", user_id, run_id, step, json.dumps(reply),
    ) is True


async def update_run_log(connection: asyncpg.Connection, user_id: str, run_id: str, *, model: str | None, tool_calls: JsonValue, tokens_in: int, tokens_out: int) -> bool:
    """Overwrite the turn's log; `finish_run` without these arguments keeps it."""
    return await connection.fetchval(
        """UPDATE harness.runs SET model=$3, tool_calls=$4::jsonb, tokens_in=$5, tokens_out=$6
           WHERE user_id=$1 AND run_id=$2 RETURNING true""",
        user_id, run_id, model, json.dumps(tool_calls), tokens_in, tokens_out,
    ) is True
