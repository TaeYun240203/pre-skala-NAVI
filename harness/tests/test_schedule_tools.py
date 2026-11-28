import json
import re
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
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


def test_register_adds_four_tools_with_journal_flags(registry: ToolRegistry) -> None:
    assert {name: spec.journal for name, spec in registry.specs.items()} == {
        "schedule_create": True, "schedule_list": False, "schedule_cancel": True, "schedule_skip": True,
    }
    shown = {tool["name"]: set(tool["parameters"]["properties"]) for tool in registry.model_tools()}
    assert shown["schedule_create"] == {"title", "task", "at", "repeat"}
    assert shown["schedule_list"] == {"date"}
    assert shown["schedule_cancel"] == {"schedule_id"}
    assert shown["schedule_skip"] == {"schedule_id", "date", "restore"}
    assert "schedule_skip" in scheduler.WAKING_TOOLS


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
    assert set(items[1]) == {"schedule_id", "title", "repeat", "next_at", "enabled", "created_at", "skip_dates"}
    assert items[1]["skip_dates"] == []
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
    # skipped dates (+09:00) are passed over like days the rule does not cover
    assert next_occurrence("weekdays", friday, friday, [date(2026, 11, 30)]) == datetime(2026, 12, 1, 7, 0, tzinfo=KST)
    assert next_occurrence("daily", friday, friday, {date(2026, 11, 28), date(2026, 11, 29)}) == monday
    assert next_occurrence("weekly", friday, friday, [date(2026, 12, 4)]) == datetime(2026, 12, 11, 7, 0, tzinfo=KST)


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
    weekdays = await registry.dispatch(chat_ctx(), "schedule_create", create_args(at=MONDAY_0730, repeat="weekdays"))
    for name, args in (("schedule_skip", {"schedule_id": weekdays.data["schedule_id"], "date": "2026-12-02"}),
                       ("schedule_list", {"date": "2026-12-02"})):
        json.dumps(asdict(await registry.dispatch(chat_ctx(), name, args)))


MONDAY_0730 = "2026-11-30T07:30:00.000+09:00"
TUESDAY_0730 = "2026-12-01T07:30:00.000+09:00"


async def weekday_alarm(registry: ToolRegistry, user_id: str = "u_1") -> str:
    created = await registry.dispatch(chat_ctx(user_id), "schedule_create", create_args(title="기상", at=MONDAY_0730, repeat="weekdays"))
    assert created.data["next_at"] == MONDAY_0730
    return created.data["schedule_id"]


async def skip(registry: ToolRegistry, schedule_id: object, day: object, user_id: str = "u_1", **more: object):
    return await registry.dispatch(chat_ctx(user_id), "schedule_skip", {"schedule_id": schedule_id, "date": day, **more})


async def fires(registry: ToolRegistry, day: str) -> dict[str, bool]:
    listed = await registry.dispatch(chat_ctx(), "schedule_list", {"date": day})
    return {item["schedule_id"]: item["fires_on_date"] for item in listed.data["schedules"]}


async def test_skip_one_later_date_keeps_the_series(registry: ToolRegistry, pool: asyncpg.Pool) -> None:
    schedule_id = await weekday_alarm(registry)
    result = await skip(registry, schedule_id, "2026-12-02")
    assert not result.is_error, result.text
    assert result.data["skip_dates"] == ["2026-12-02"] and result.data["next_at"] == MONDAY_0730
    assert result.data["repeat"] == "weekdays" and result.data["schedule_id"] == schedule_id
    again = await skip(registry, schedule_id, "2026-12-02")  # the same date twice changes nothing
    assert again.data == result.data
    [row] = await rows(pool)
    assert row["skip_dates"] == [date(2026, 12, 2)]


async def test_skipping_the_next_run_advances_next_at_and_restore_brings_it_back(registry: ToolRegistry) -> None:
    schedule_id = await weekday_alarm(registry)
    first = await skip(registry, schedule_id, "2026-11-30")
    assert first.data["next_at"] == TUESDAY_0730 and first.data["skip_dates"] == ["2026-11-30"]
    second = await skip(registry, schedule_id, "2026-12-01")
    assert second.data["next_at"] == "2026-12-02T07:30:00.000+09:00"
    assert second.data["skip_dates"] == ["2026-11-30", "2026-12-01"]
    restored = await skip(registry, schedule_id, "2026-11-30", restore=True)
    assert not restored.is_error, restored.text
    assert restored.data["next_at"] == MONDAY_0730 and restored.data["skip_dates"] == ["2026-12-01"]
    # a restored date later than next_at only leaves the list
    await skip(registry, schedule_id, "2026-12-04")
    later = await skip(registry, schedule_id, "2026-12-04", restore=True)
    assert later.data["next_at"] == MONDAY_0730 and later.data["skip_dates"] == ["2026-12-01"]
    # restoring a date that was never skipped is a no-op, not an error
    same = await skip(registry, schedule_id, "2026-12-03", restore=True)
    assert not same.is_error and same.data == later.data


async def test_list_with_date_says_which_schedules_fire(registry: ToolRegistry, pool: asyncpg.Pool) -> None:
    alarm = await weekday_alarm(registry)
    once = (await registry.dispatch(chat_ctx(), "schedule_create", create_args(at="2026-12-02T09:00:00+09:00"))).data["schedule_id"]
    off = (await registry.dispatch(chat_ctx(), "schedule_create", create_args(title="꺼짐", at=MONDAY_0730, repeat="daily"))).data["schedule_id"]
    async with pool.acquire() as connection:
        await store.update_schedule(connection, "u_1", off, enabled=False)
    plain = await registry.dispatch(chat_ctx(), "schedule_list", {})
    assert all("fires_on_date" not in item for item in plain.data["schedules"])
    assert await fires(registry, "2026-12-02") == {alarm: True, once: True, off: False}
    await skip(registry, alarm, "2026-12-02")
    assert await fires(registry, "2026-12-02") == {alarm: False, once: True, off: False}
    assert await fires(registry, "2026-12-03") == {alarm: True, once: False, off: False}
    await skip(registry, alarm, "2026-12-02", restore=True)
    assert await fires(registry, "2026-12-02") == {alarm: True, once: True, off: False}
    assert await fires(registry, "2026-12-05") == {alarm: False, once: False, off: False}  # Saturday
    assert await fires(registry, "2026-11-27") == {alarm: False, once: False, off: False}  # before the next run
    for bad in ("12/02", "2026-12-02T07:00:00+09:00", "", 20261202):
        result = await registry.dispatch(chat_ctx(), "schedule_list", {"date": bad})
        assert result.is_error and result.text.startswith("bad_argument: "), bad


async def test_skip_rejects_once_schedules_and_points_to_cancel(registry: ToolRegistry, pool: asyncpg.Pool) -> None:
    created = await registry.dispatch(chat_ctx(), "schedule_create", create_args())
    result = await skip(registry, created.data["schedule_id"], "2026-11-29")
    assert result.is_error and result.text.startswith("bad_argument: ") and "schedule_cancel" in result.text
    [row] = await rows(pool)
    assert row["skip_dates"] == [] and row["next_at"] == datetime.fromisoformat(TOMORROW_7)


@pytest.mark.parametrize("day, code", [
    ("2026-12-05", "bad_time"),   # Saturday: a weekdays schedule does not run
    ("2026-11-27", "bad_time"),   # already past
    ("2026-11-28", "bad_time"),   # today, and a weekend day
    ("12월 2일", "bad_argument"),
    ("2026-12-02T07:30:00+09:00", "bad_argument"),
    ("2026-02-30", "bad_argument"),
    (None, "bad_argument"),
])
async def test_skip_rejects_dates_the_schedule_does_not_run_on(registry: ToolRegistry, pool: asyncpg.Pool, day: object, code: str) -> None:
    schedule_id = await weekday_alarm(registry)
    for restore in (False, True):
        result = await skip(registry, schedule_id, day, restore=restore)
        assert result.is_error and result.text.startswith(code + ": "), result.text
    [row] = await rows(pool)
    assert row["skip_dates"] == [] and row["next_at"] == datetime.fromisoformat(MONDAY_0730)


async def test_skip_rejects_other_weekdays_of_a_weekly_schedule_and_bad_restore(registry: ToolRegistry) -> None:
    weekly = await registry.dispatch(chat_ctx(), "schedule_create", create_args(at=MONDAY_0730, repeat="weekly"))
    schedule_id = weekly.data["schedule_id"]
    assert (await skip(registry, schedule_id, "2026-12-01")).text.startswith("bad_time: ")
    moved = await skip(registry, schedule_id, "2026-11-30")
    assert moved.data["next_at"] == "2026-12-07T07:30:00.000+09:00"
    for restore in ("true", 1):
        result = await skip(registry, schedule_id, "2026-12-07", restore=restore)
        assert result.is_error and result.text.startswith("bad_argument: ")
    # null for an optional argument means it was left out
    assert (await skip(registry, schedule_id, "2026-12-07", restore=None)).data["skip_dates"] == ["2026-11-30", "2026-12-07"]
    assert "fires_on_date" not in (await registry.dispatch(chat_ctx(), "schedule_list", {"date": None})).data["schedules"][0]


async def test_skip_other_users_schedule_is_not_found(registry: ToolRegistry, pool: asyncpg.Pool) -> None:
    theirs = await weekday_alarm(registry, "u_2")
    for schedule_id in (theirs, "s_999"):
        result = await skip(registry, schedule_id, "2026-11-30")
        assert result.is_error and result.text.startswith("not_found: ")
    assert (await skip(registry, None, "2026-11-30")).text.startswith("bad_argument: ")
    [row] = await rows(pool)
    assert row["skip_dates"] == [] and row["next_at"] == datetime.fromisoformat(MONDAY_0730)


async def test_skip_replays_from_the_journal(pool: asyncpg.Pool) -> None:
    registry = ToolRegistry(pool=pool)
    scheduler.register(registry, pool=pool, settings=SETTINGS, clock=lambda: NOW)
    async with pool.acquire() as connection:
        trigger_id, _ = await store.admit_trigger(connection, "u_1", "chat", "128", {"type": "chat", "message_id": 128})
        run_id = await store.open_run(connection, "u_1", [trigger_id])
    ctx = SimpleNamespace(**{**vars(chat_ctx()), "run_id": run_id, "anchor_trigger_id": trigger_id, "trigger_ids": (trigger_id,)})
    schedule_id = (await registry.copy().dispatch(ctx, "schedule_create", create_args(at=MONDAY_0730, repeat="weekdays"))).data["schedule_id"]
    first = await registry.copy().dispatch(ctx, "schedule_skip", {"schedule_id": schedule_id, "date": "2026-11-30"})
    assert not first.is_error, first.text
    # The run replays after a crash: the same first schedule_skip call answers from the journal and does not run again.
    replayed = await registry.copy().dispatch(ctx, "schedule_skip", {"schedule_id": schedule_id, "date": "2026-11-30", "restore": True})
    assert replayed.data == first.data
    [row] = await rows(pool)
    assert row["skip_dates"] == [date(2026, 11, 30)] and row["next_at"] == datetime.fromisoformat(TUESDAY_0730)
