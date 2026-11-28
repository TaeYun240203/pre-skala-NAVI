import json
import re
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import asyncpg
import pytest

from harness import scheduler, store
from harness.config import Settings
from harness.domain import KST, TRIGGER_BODY
from harness.scheduler import next_occurrence
from harness.tools import ToolRegistry

NOW = datetime(2026, 11, 28, 12, 41, 30, tzinfo=KST)  # Saturday
TOMORROW_7 = "2026-11-29T07:00:00.000+09:00"
SETTINGS = Settings(database_url="unused", llm_provider="scripted")


def chat_ctx(user_id: str = "u_1", message_id: int = 128) -> SimpleNamespace:
    trigger = TRIGGER_BODY.validate_json(json.dumps(
        {"type": "chat", "message_id": message_id, "text": "내일 7시에 깨워줘", "at": "2026-11-28T12:40:58.200+09:00"})
    )
    return SimpleNamespace(user_id=user_id, run_id="r_1", anchor_trigger_id="t_1", trigger_ids=("t_1",), triggers=(trigger,))


def aom_ctx(user_id: str = "u_1") -> SimpleNamespace:
    trigger = TRIGGER_BODY.validate_json(json.dumps({
        "type": "aom", "event_id": "e_1", "kind": "event", "context": {},
        "when": {"start": "2026-11-28T12:41:03.000+09:00", "end": "2026-11-28T12:41:20.000+09:00"},
    }))
    return SimpleNamespace(user_id=user_id, run_id="r_2", anchor_trigger_id="t_2", trigger_ids=("t_2",), triggers=(trigger,))


@pytest.fixture
def registry(pool: asyncpg.Pool) -> ToolRegistry:
    registry = ToolRegistry()
    scheduler.register(registry, pool=pool, settings=SETTINGS, clock=lambda: NOW)
    return registry


def create_args(**overrides: object) -> dict:
    return {"title": "모닝콜", "task": "깨우고 오늘 일정 알려주기", "at": TOMORROW_7, "repeat": "once", **overrides}


async def rows(pool: asyncpg.Pool) -> list[asyncpg.Record]:
    async with pool.acquire() as connection:
        return await connection.fetch("SELECT * FROM harness.schedules ORDER BY schedule_id")


def test_register_adds_three_tools_with_journal_flags(registry: ToolRegistry) -> None:
    assert {name: registry.get(name).journal for name in ("schedule_create", "schedule_list", "schedule_cancel")} == {
        "schedule_create": True, "schedule_list": False, "schedule_cancel": True,
    }
    shown = {tool["name"]: set(tool["parameters"]["properties"]) for tool in registry.model_tools()}
    assert shown["schedule_create"] == {"title", "task", "at", "repeat"}
    assert shown["schedule_cancel"] == {"schedule_id"}


async def test_create_and_list(registry: ToolRegistry, pool: asyncpg.Pool) -> None:
    created = await registry.dispatch(chat_ctx(), "schedule_create", create_args())
    assert not created.is_error, created.text
    daily = await registry.dispatch(
        chat_ctx(), "schedule_create", create_args(title="뉴스", at="2026-11-28T13:00:00+09:00", repeat="daily"),
    )
    listed = await registry.dispatch(chat_ctx(), "schedule_list", {})
    assert not listed.is_error
    items = listed.data["schedules"]
    assert [item["schedule_id"] for item in items] == [daily.data["schedule_id"], created.data["schedule_id"]]  # nearest first
    assert set(items[1]) == {"schedule_id", "title", "repeat", "next_at", "enabled", "created_at"}
    assert items[1] == created.data
    assert items[1]["title"] == "모닝콜" and items[1]["repeat"] == "once" and items[1]["enabled"] is True
    assert items[1]["next_at"] == TOMORROW_7
    assert items[0]["next_at"] == "2026-11-28T13:00:00.000+09:00"
    assert items[1]["created_at"].endswith("+09:00")
    (row, _) = await rows(pool)
    assert row["user_id"] == "u_1" and row["task"] == "깨우고 오늘 일정 알려주기" and row["created_from"] == 128


async def test_created_from_is_null_without_chat_anchor(registry: ToolRegistry, pool: asyncpg.Pool) -> None:
    result = await registry.dispatch(aom_ctx(), "schedule_create", create_args())
    assert not result.is_error, result.text
    assert [row["created_from"] for row in await rows(pool)] == [None]


async def test_at_in_other_offset_is_stored_as_the_same_instant(registry: ToolRegistry) -> None:
    result = await registry.dispatch(chat_ctx(), "schedule_create", create_args(at="2026-11-28T22:00:00Z"))
    assert result.data["next_at"] == TOMORROW_7


async def test_weekdays_at_on_weekend_starts_monday(registry: ToolRegistry) -> None:
    result = await registry.dispatch(chat_ctx(), "schedule_create", create_args(at=TOMORROW_7, repeat="weekdays"))
    assert result.data["next_at"] == "2026-11-30T07:00:00.000+09:00"


@pytest.mark.parametrize("at", ["2026-11-28T12:41:29.999+09:00", "2026-11-28T12:41:30+09:00", "2025-01-01T00:00:00+09:00"])
async def test_past_time_is_bad_time(registry: ToolRegistry, pool: asyncpg.Pool, at: str) -> None:
    result = await registry.dispatch(chat_ctx(), "schedule_create", create_args(at=at))
    assert result.is_error and result.text.startswith("bad_time: ")
    assert await rows(pool) == []


@pytest.mark.parametrize("title, ok", [("", False), ("가", True), ("가" * 20, True), ("가" * 21, False), ("   ", False)])
async def test_title_boundaries(registry: ToolRegistry, pool: asyncpg.Pool, title: str, ok: bool) -> None:
    result = await registry.dispatch(chat_ctx(), "schedule_create", create_args(title=title))
    assert result.is_error is not ok
    if not ok:
        assert result.text.startswith("bad_argument: ")
    assert len(await rows(pool)) == int(ok)


async def test_title_over_20_chars_is_bad_argument(registry: ToolRegistry, pool: asyncpg.Pool) -> None:
    result = await registry.dispatch(chat_ctx(), "schedule_create", create_args(title="a" * 21))
    assert result.is_error and result.text.startswith("bad_argument: ")
    assert await rows(pool) == []


@pytest.mark.parametrize("overrides", [
    {"at": "2026-11-29T07:00:00"},
    {"at": "2026-11-29"},
    {"at": "tomorrow 7am"},
    {"at": "2026-13-01T07:00:00+09:00"},
    {"at": 1764367200},
    {"at": None},
    {"repeat": "monthly"},
    {"repeat": "Daily"},
    {"repeat": None},
    {"task": ""},
    {"task": "  \n"},
    {"task": 5},
    {"title": None},
    {"title": "a\x00b"},
])
async def test_malformed_create_is_bad_argument(registry: ToolRegistry, pool: asyncpg.Pool, overrides: dict) -> None:
    result = await registry.dispatch(chat_ctx(), "schedule_create", create_args(**overrides))
    assert result.is_error and result.text.startswith("bad_argument: "), result.text
    assert await rows(pool) == []


@pytest.mark.parametrize("missing", ["title", "task", "at", "repeat"])
async def test_missing_create_argument_is_bad_argument(registry: ToolRegistry, missing: str) -> None:
    args = create_args()
    del args[missing]
    result = await registry.dispatch(chat_ctx(), "schedule_create", args)
    assert result.is_error and result.text.startswith("bad_argument: ")


async def test_model_supplied_user_id_is_ignored(registry: ToolRegistry, pool: asyncpg.Pool) -> None:
    result = await registry.dispatch(chat_ctx("u_1"), "schedule_create", create_args(user_id="u_2"))
    assert not result.is_error
    assert [row["user_id"] for row in await rows(pool)] == ["u_1"]


def test_next_occurrence_daily_weekdays_weekly() -> None:
    friday = datetime(2026, 11, 27, 7, 0, tzinfo=KST)
    monday = datetime(2026, 11, 30, 7, 0, tzinfo=KST)
    assert next_occurrence("daily", friday, friday) == datetime(2026, 11, 28, 7, 0, tzinfo=KST)
    assert next_occurrence("weekdays", friday, friday) == monday  # Friday -> Monday
    assert next_occurrence("weekdays", monday, monday) == datetime(2026, 12, 1, 7, 0, tzinfo=KST)
    assert next_occurrence("weekly", friday, friday) == datetime(2026, 12, 4, 7, 0, tzinfo=KST)
    assert next_occurrence("once", friday, friday) is None
    # catch-up: the first occurrence after `now`, keeping the wall-clock time in +09:00
    late = datetime(2026, 12, 9, 12, 0, tzinfo=KST)  # Wednesday noon
    assert next_occurrence("daily", friday, late) == datetime(2026, 12, 10, 7, 0, tzinfo=KST)
    assert next_occurrence("weekdays", friday, late) == datetime(2026, 12, 10, 7, 0, tzinfo=KST)
    assert next_occurrence("weekly", friday, late) == datetime(2026, 12, 11, 7, 0, tzinfo=KST)
    assert next_occurrence("daily", friday, datetime(2026, 12, 9, 6, 59, tzinfo=KST)) == datetime(2026, 12, 9, 7, 0, tzinfo=KST)
    # 22:00 UTC Thursday is 07:00 Friday in +09:00
    result = next_occurrence("weekdays", datetime(2026, 11, 26, 22, 0, tzinfo=timezone.utc), friday)
    assert result == monday and result.utcoffset() == timedelta(hours=9)
    with pytest.raises(ValueError):
        next_occurrence("monthly", friday, friday)


async def test_cancel_removes_own_schedule(registry: ToolRegistry, pool: asyncpg.Pool) -> None:
    created = await registry.dispatch(chat_ctx(), "schedule_create", create_args())
    result = await registry.dispatch(chat_ctx(), "schedule_cancel", {"schedule_id": created.data["schedule_id"]})
    assert not result.is_error and result.data == {"schedule_id": created.data["schedule_id"], "cancelled": True}
    assert await rows(pool) == []
    again = await registry.dispatch(chat_ctx(), "schedule_cancel", {"schedule_id": created.data["schedule_id"]})
    assert again.is_error and again.text.startswith("not_found: ")


async def test_cancel_other_users_schedule_is_not_found(registry: ToolRegistry, pool: asyncpg.Pool) -> None:
    theirs = await registry.dispatch(chat_ctx("u_2"), "schedule_create", create_args(title="남의 예약"))
    result = await registry.dispatch(chat_ctx("u_1"), "schedule_cancel", {"schedule_id": theirs.data["schedule_id"]})
    assert result.is_error and result.text.startswith("not_found: ")
    assert [row["user_id"] for row in await rows(pool)] == ["u_2"]
    for bad in ("s_999", "", None, 12):
        unknown = await registry.dispatch(chat_ctx("u_1"), "schedule_cancel", {"schedule_id": bad})
        assert unknown.is_error and unknown.text.split(":")[0] in {"not_found", "bad_argument"}
    assert len(await rows(pool)) == 1


async def test_list_is_per_user(registry: ToolRegistry) -> None:
    await registry.dispatch(chat_ctx("u_2"), "schedule_create", create_args(title="남의 예약"))
    mine = await registry.dispatch(chat_ctx("u_1"), "schedule_create", create_args())
    listed = await registry.dispatch(chat_ctx("u_1"), "schedule_list", {})
    assert [item["schedule_id"] for item in listed.data["schedules"]] == [mine.data["schedule_id"]]
    empty = await registry.dispatch(chat_ctx("u_3"), "schedule_list", {})
    assert empty.data == {"schedules": []}


async def test_ids_look_like_s_number(registry: ToolRegistry) -> None:
    ids = [
        (await registry.dispatch(chat_ctx(), "schedule_create", create_args(title=f"예약 {n}"))).data["schedule_id"]
        for n in range(3)
    ]
    assert all(re.fullmatch(r"s_[1-9][0-9]*", schedule_id) for schedule_id in ids)
    assert len(set(ids)) == 3


async def test_journaled_handlers_write_only_through_the_given_connection(pool: asyncpg.Pool) -> None:
    clock = lambda: NOW  # noqa: E731
    async with pool.acquire() as setup:
        kept = await store.create_schedule(setup, "u_1", "유지", "할 일", "once", NOW + timedelta(days=1))
    async with pool.acquire() as connection:
        transaction = connection.transaction()
        await transaction.start()
        created = await scheduler.schedule_create(chat_ctx(), create_args(), conn=connection, pool=pool, clock=clock)
        cancelled = await scheduler.schedule_cancel(
            chat_ctx(), {"schedule_id": kept["schedule_id"]}, conn=connection, pool=pool, clock=clock,
        )
        assert not created.is_error and not cancelled.is_error
        assert [row["schedule_id"] for row in await rows(pool)] == [kept["schedule_id"]]
        await transaction.rollback()
    assert [row["schedule_id"] for row in await rows(pool)] == [kept["schedule_id"]]


async def test_handlers_without_conn_use_the_pool(pool: asyncpg.Pool) -> None:
    clock = lambda: NOW  # noqa: E731
    created = await scheduler.schedule_create(chat_ctx(), create_args(), pool=pool, clock=clock)
    listed = await scheduler.schedule_list(chat_ctx(), {}, pool=pool, clock=clock)
    assert listed.data["schedules"] == [created.data]
    cancelled = await scheduler.schedule_cancel(chat_ctx(), {"schedule_id": created.data["schedule_id"]}, pool=pool, clock=clock)
    assert not cancelled.is_error and await rows(pool) == []


async def test_results_are_json_ready_for_the_journal(registry: ToolRegistry) -> None:
    for name, args in (("schedule_create", create_args()), ("schedule_list", {}), ("schedule_create", create_args(title=""))):
        json.dumps(asdict(await registry.dispatch(chat_ctx(), name, args)))
