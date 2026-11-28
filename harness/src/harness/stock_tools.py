"""Listed-company watches and daily stock-drop alert decisions."""

import re
from collections.abc import Callable
from datetime import datetime, time
from decimal import Decimal

import asyncpg
import httpx

from harness import scheduler, store
from harness.adapters.mcp import ToolResult
from harness.config import Settings
from harness.daum import DaumClient, DaumUnavailable
from harness.domain import KST, format_time
from harness.kis import KisClient, KisUnavailable
from harness.memory_tools import text_argument
from harness.tools import ToolRegistry, ToolSpec, TurnContextLike

CHART_URL = "https://m.stock.naver.com/fchart/domestic/stock/{code}"


def alert_result(row: asyncpg.Record, watch: asyncpg.Record, should_alert: bool) -> ToolResult:
    as_of = row["as_of"].astimezone(KST)
    label = "종가" if as_of.time() >= time(15, 30) else "기준"
    context = watch["heard_context"] or "대화에서"
    text = (f"Navi · 오늘 {context} 들은 {watch['name']}\n"
            f"{as_of:%H:%M} {label} {row['price']:,}원, 전일 종가보다 {abs(row['change_pct']):.1f}% 하락했어요.")
    return ToolResult(data={
        "should_alert": should_alert, "notify_text": text if should_alert else None,
        "name": watch["name"], "code": watch["code"], "price": row["price"],
        "prev_close": row["prev_close"], "change_pct": float(row["change_pct"]), "as_of": format_time(as_of),
    })


def register(registry: ToolRegistry, *, pool: asyncpg.Pool, settings: Settings,
             clock: Callable[[], datetime], transport: httpx.AsyncBaseTransport | None = None) -> None:
    kis = KisClient(pool, settings, clock=clock, transport=transport)
    daum = DaumClient(transport=transport)
    use_kis = bool(settings.kis_app_key and settings.kis_app_secret)

    async def stock_watch(ctx: TurnContextLike, args: dict, *, conn: asyncpg.Connection | None = None) -> ToolResult:
        name = text_argument(args, "name")
        context = text_argument(args, "heard_context")
        if name is None or "\x00" in name or len(name) > 100:
            return ToolResult(is_error=True, text="bad_argument: name must be 1-100 characters")
        if "heard_context" in args and (context is None or len(context) > 40 or any(c in context for c in "\n\r\x00")):
            return ToolResult(is_error=True, text="bad_argument: heard_context must be a short single-line phrase")
        async with scheduler._connection(pool, conn) as connection, connection.transaction():
            candidates = await connection.fetch("""SELECT code,name,market FROM harness.stock_master
                WHERE name=$1 ORDER BY code""", name)
            if not candidates:
                candidates = await connection.fetch("""SELECT code,name,market FROM harness.stock_master
                    WHERE strpos(lower(name),lower($1))>0
                    ORDER BY (starts_with(lower(name),lower($1))) DESC,name,code""", name)
            if not candidates:
                return ToolResult(is_error=True, text="not_found: No listed company matches; stock master must be loaded")
            if len(candidates) > 1:
                return ToolResult(data={"saved": False, "candidates": [dict(row) for row in candidates]})
            stock = candidates[0]
            watch = await connection.fetchrow("""INSERT INTO harness.stock_watches
                (user_id,code,name,heard_context,trigger_id) VALUES ($1,$2,$3,$4,$5)
                ON CONFLICT (user_id,code) DO UPDATE SET code=EXCLUDED.code RETURNING *""",
                                             ctx.user_id, stock["code"], stock["name"], context, ctx.anchor_trigger_id)
            schedule_id = watch["schedule_id"]
            if schedule_id is None:
                now = clock().astimezone(KST)
                at = datetime.combine(now.date(), time.fromisoformat(settings.stock_check_time), KST)
                at = scheduler.first_occurrence("weekdays", at) if at > now else scheduler.next_occurrence("weekdays", at, now)
                task = (f'Call stock_check(code="{stock["code"]}"). Only if should_alert=true, call '
                        'send_chat exactly once with text=notify_text verbatim, notify="alert". '
                        'If should_alert=false or the tool fails, send nothing. Do not add commentary or another message.')
                schedule = await store.create_schedule(connection, ctx.user_id, (stock["name"] + " 주가")[:20], task, "weekdays", at)
                schedule_id = schedule["schedule_id"]
                await connection.execute("UPDATE harness.stock_watches SET schedule_id=$3 WHERE user_id=$1 AND code=$2",
                                         ctx.user_id, stock["code"], schedule_id)
        return ToolResult(data={"saved": True, "code": stock["code"], "name": stock["name"], "schedule_id": schedule_id,
                                "chart_url": CHART_URL.format(code=stock["code"])})

    async def stock_check(ctx: TurnContextLike, args: dict, *, conn: asyncpg.Connection | None = None) -> ToolResult:
        code = text_argument(args, "code")
        if code is None or re.fullmatch(r"[0-9]{6}", code) is None:
            return ToolResult(is_error=True, text="bad_argument: code must have six digits")
        now = clock().astimezone(KST)
        async with pool.acquire() as connection:
            watch = await connection.fetchrow("SELECT * FROM harness.stock_watches WHERE user_id=$1 AND code=$2", ctx.user_id, code)
            existing = await connection.fetchrow("SELECT * FROM harness.stock_alerts WHERE user_id=$1 AND code=$2 AND trade_date=$3",
                                                 ctx.user_id, code, now.date())
        if watch is None:
            return ToolResult(is_error=True, text="not_found: This user has no watch for that code")
        if existing is not None:
            return alert_result(existing, watch, existing["trigger_id"] == ctx.anchor_trigger_id)
        try:
            quote = await (kis if use_kis else daum).quote(code)
        except KisUnavailable as error:
            return ToolResult(is_error=True, text=f"kis_unavailable: {error}")
        except DaumUnavailable as error:
            return ToolResult(is_error=True, text=f"daum_unavailable: {error}")
        should_alert = (quote.as_of.date() == now.date() and now.weekday() < 5
                        and quote.price < quote.prev_close and quote.change_pct <= -Decimal(str(settings.stock_drop_pct)))
        if not should_alert:
            return ToolResult(data={"should_alert": False, "notify_text": None, "name": watch["name"], "code": code,
                                    "price": quote.price, "prev_close": quote.prev_close,
                                    "change_pct": float(quote.change_pct), "as_of": format_time(quote.as_of)})
        async with pool.acquire() as connection, connection.transaction():
            await connection.execute("""INSERT INTO harness.stock_alerts
                (user_id,code,trade_date,trigger_id,price,prev_close,change_pct,as_of)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8) ON CONFLICT (user_id,code,trade_date) DO NOTHING""",
                                     ctx.user_id, code, quote.as_of.date(), ctx.anchor_trigger_id,
                                     quote.price, quote.prev_close, quote.change_pct, quote.as_of)
            row = await connection.fetchrow("SELECT * FROM harness.stock_alerts WHERE user_id=$1 AND code=$2 AND trade_date=$3",
                                            ctx.user_id, code, quote.as_of.date())
        return alert_result(row, watch, row["trigger_id"] == ctx.anchor_trigger_id)

    registry.extend([
        ToolSpec("stock_watch",
                 "On an AOM interest event about a listed company/stock the user heard, or when the user talks "
                 "about one in chat, remember it and schedule "
                 "a weekday price check. name is the actual listed company name, not a guessed ticker. "
                 "heard_context is a short phrase such as 회사에서. When candidates are ambiguous, ask the user "
                 "via send_chat buttons bearing the candidate names; save only after they choose. "
                 "After a save, show the stock's chart on the user's workspace screen without asking: "
                 "computer_shell(target='workspace', command='browser ' + chart_url). If it succeeds, send one short "
                 "send_chat with notify='silent' and panel='monitor' (e.g. '삼성전자 차트를 띄웠어요.') so the app opens "
                 "that screen; if it fails, say nothing about it. Otherwise a successful watch needs no immediate "
                 "message; the scheduled check sends any drop alert.",
                 {"type": "object", "properties": {"name": {"type": "string"}, "heard_context": {"type": "string"}},
                  "required": ["name"], "additionalProperties": False}, stock_watch, journal=True),
        ToolSpec("stock_check",
                 "Check a watched six-digit stock code (Daum Finance quote, or KIS when its keys are set). "
                 "Only when should_alert=true, send notify_text "
                 "verbatim in exactly one send_chat(notify='alert'); otherwise send nothing, including on errors. "
                 "The text contains the stock, price, previous-close drop rate and actual quote minute for the lock screen.",
                 {"type": "object", "properties": {"code": {"type": "string", "pattern": "^[0-9]{6}$"}},
                  "required": ["code"], "additionalProperties": False}, stock_check),
    ])
