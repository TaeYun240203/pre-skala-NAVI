import json
from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from harness import hospital_tools
from harness.adapters.mcp import ToolResult
from harness.config import Settings
from harness.domain import KST
from harness.fakes.scripted_llm import ScriptedLLM
from harness.hospital_search import Clinic, SearchResult
from harness.tools import ToolRegistry, ToolSpec
from harness.turn import TurnState, first_message, wrap_send_chat
from test_turn import AOM, CHAT, NOW, SETTINGS, call, reply, start_turn, turn

DAY = "2026-12-02"
CLINIC = Clinic(name="느티정형외과", address="서울 종로구 테스트로 1", phone="02-123-4567",
                hours_for_that_weekday={"open": "09:00", "close": "18:00"},
                lunch_break={"open": "12:00", "close": "13:00"}, source_url="https://clinic.example.test")
ARGS = {"patient": "어머니", "symptom": "발목", "department": "정형외과", "date": DAY, "address": "서울 종로구"}


def registry_for(pool, clinics=None):
    seen = []

    async def search(address, department, symptom, day):
        seen.append((address, department, symptom, day))
        return [CLINIC] if clinics is None else clinics

    registry = ToolRegistry(pool=pool)
    hospital_tools.register(registry, pool=pool, settings=SETTINGS, clock=lambda: NOW, search=search)
    return registry, seen


@pytest.mark.parametrize("patch,expected", [
    ({"preferred_time": "13:00"}, "13:00"),
    ({}, "10:00"),
    ({"preferred_time": "12:00"}, "10:00"),
    ({"preferred_time": "11:45"}, "10:00"),
    ({"preferred_time": "17:45"}, "10:00"),
    ({"not_before": "12:00"}, "13:00"),
    ({"not_before": "10:01"}, "11:00"),
    ({"preferred_time": "10:00", "not_before": "13:01"}, "14:00"),
])
async def test_slot_selection(pool, patch, expected):
    # Given verified hours and a fixed KST clock.
    ctx = await start_turn(pool)
    registry, seen = registry_for(pool)
    # When a clinic proposal is requested.
    result = await registry.dispatch(ctx, "hospital_find", {**ARGS, **patch})
    # Then the full slot fits hours and lunch, with a tool-computed weekday.
    assert not result.is_error
    assert result.data["start"] == f"{DAY}T{expected}:00+09:00"
    assert datetime.fromisoformat(result.data["end"]) - datetime.fromisoformat(result.data["start"]) == timedelta(minutes=30)
    assert result.data["weekday"] == "수요일"
    assert seen[0][3].weekday() == 2
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM harness.hospital_offers WHERE offer_id=$1", result.data["offer_id"])
    assert (row["status"], row["message_id"], row["trigger_id"]) == ("proposed", None, ctx.anchor_trigger_id)


@pytest.mark.parametrize("patch", [{"date": "2026-11-27"}, {"date": "2026-02-30"},
                                    {"date": "20261202"}, {"date": "2026-12-02 수요일"},
                                    {"preferred_time": "25:00"}, {"not_before": "tomorrow"}])
async def test_invalid_date_or_time_rejected_before_search(pool, patch):
    ctx = await start_turn(pool)
    registry, seen = registry_for(pool)
    result = await registry.dispatch(ctx, "hospital_find", {**ARGS, **patch})
    assert result.is_error and result.text.startswith("bad_argument:")
    assert seen == []


@pytest.mark.parametrize("preferred,expected", [(None, "13:00"), ("15:30", "15:30")])
async def test_unknown_hours(pool, preferred, expected):
    ctx = await start_turn(pool)
    registry, _ = registry_for(pool, [CLINIC.model_copy(update={"hours_for_that_weekday": None, "lunch_break": None})])
    args = {**ARGS, **({"preferred_time": preferred} if preferred else {})}
    result = await registry.dispatch(ctx, "hospital_find", args)
    assert result.data["hours_unknown"] is True
    assert result.data["start"] == f"{DAY}T{expected}:00+09:00"


async def test_selects_next_clinic_and_respects_open_plus_one_hour(pool):
    ctx = await start_turn(pool)
    other = Clinic.model_validate({**CLINIC.model_dump(), "name": "다른정형외과", "hours_for_that_weekday": {"open": "10:30", "close": "18:00"}})
    registry, _ = registry_for(pool, [CLINIC, other])
    result = await registry.dispatch(ctx, "hospital_find", {**ARGS, "exclude_clinics": [CLINIC.name]})
    assert result.data["clinic"]["name"] == "다른정형외과"
    assert result.data["start"] == f"{DAY}T13:00:00+09:00"


@pytest.mark.parametrize("clinics,patch", [([], {}), ([CLINIC], {"not_before": "18:00"}),
                                         ([CLINIC], {"exclude_clinics": [CLINIC.name]})])
async def test_no_slot_is_not_saved(pool, clinics, patch):
    ctx = await start_turn(pool)
    registry, _ = registry_for(pool, clinics)
    result = await registry.dispatch(ctx, "hospital_find", {**ARGS, **patch})
    assert result.is_error and result.text.startswith("no_clinic_slot:")
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM harness.hospital_offers") == 0


@pytest.mark.parametrize("approval", ["correct", "typed", "wrong_message", "other_button", "no_reply", "aom", "other_user", "unlinked"])
async def test_booking_requires_message_bound_button_and_is_idempotent(pool, approval):
    # Given a saved offer attached to one delivered chat message.
    ctx = await start_turn(pool)
    registry, _ = registry_for(pool)
    offered = await registry.dispatch(ctx, "hospital_find", {**ARGS, "preferred_time": "13:00"})
    offer_id = offered.data["offer_id"]
    if approval != "unlinked":
        async with pool.acquire() as conn:
            await conn.execute("UPDATE harness.hospital_offers SET message_id=42")
    body = {**CHAT, "message_id": 129, "source": "button", "text": "예약 요청", "reply_to": 42}
    if approval == "typed":
        body["source"] = "typed"
    if approval == "wrong_message":
        body["reply_to"] = 43
    if approval == "other_button":
        body["text"] = "다른 시간"
    if approval == "no_reply":
        body["reply_to"] = None
    if approval == "aom":
        body = AOM
    pressed = await start_turn(pool, body, user_id="u_2" if approval == "other_user" else "u_1")
    # When approval is requested (and retried).
    result = await registry.dispatch(pressed, "booking_request", {"offer_id": offer_id})
    repeated = await registry.dispatch(pressed, "booking_request", {"offer_id": offer_id})
    # Then only the matching button succeeds, returning stable account-compatible args.
    if approval == "correct":
        assert not result.is_error and repeated.data == result.data
        args = result.data["calendar_create_event"]
        assert args == {"title": "[예약 요청] 느티정형외과 · 어머니 발목", "start": f"{DAY}T13:00:00+09:00",
                        "end": f"{DAY}T13:30:00+09:00", "all_day": False, "location": CLINIC.address,
                        "description": f"전화: {CLINIC.phone}\n병원에 전화해 예약을 확정해 주세요\n출처: {CLINIC.source_url}"}
    else:
        assert result.is_error and result.text.startswith("needs_approval:")
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT status FROM harness.hospital_offers WHERE offer_id=$1", offer_id) == ("requested" if approval == "correct" else "proposed")


@pytest.mark.parametrize("buttons,delivery,linked", [
    (["예약 요청", "다른 시간"], ToolResult(data={"id": 42}), 42),
    (["다른 시간"], ToolResult(data={"id": 42}), None),
    (["예약 요청"], ToolResult(is_error=True, text="internal: offline"), None),
    (["예약 요청"], ToolResult(text="missing id"), None),
])
async def test_send_chat_links_only_delivered_request_button(pool, buttons, delivery, linked):
    ctx = await start_turn(pool)
    registry, _ = registry_for(pool)
    await registry.dispatch(ctx, "hospital_find", ARGS)

    async def send(ctx, args, *, conn=None):
        return delivery

    spec = wrap_send_chat(ToolSpec("send_chat", "", {}, send), pool, TurnState(), "proactive")
    await spec.handler(ctx, {"text": "Offer", "buttons": buttons})
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT message_id FROM harness.hospital_offers") == linked


async def test_replayed_proposal_and_delivery_are_one_offer(pool):
    ctx = await start_turn(pool)
    registry, seen = registry_for(pool)

    async def send(ctx, args, *, conn=None):
        return ToolResult(data={"id": 42})

    registry.add(ToolSpec("send_chat", "", {"properties": {"text": {}, "buttons": {}}}, send))
    llm = ScriptedLLM([reply(call("hospital_find", **ARGS)), reply(call("send_chat", text="Offer", buttons=["예약 요청", "다른 시간"])), reply()])
    await turn(pool, llm, [], registry)(ctx)
    await turn(pool, ScriptedLLM(), [], registry)(ctx)
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT message_id FROM harness.hospital_offers")
    assert [row["message_id"] for row in rows] == [42]
    assert len(seen) == 1


async def test_button_prompt_exposes_offer_for_later_turn(pool):
    ctx = await start_turn(pool)
    registry, _ = registry_for(pool)
    offered = await registry.dispatch(ctx, "hospital_find", ARGS)
    async with pool.acquire() as conn:
        await conn.execute("UPDATE harness.hospital_offers SET message_id=42")
    pressed = await start_turn(pool, {**CHAT, "message_id": 129, "source": "button", "text": "다른 시간", "reply_to": 42})
    message = await first_message(pool, pressed, NOW)
    data = json.loads(message["content"][-1]["text"].split("\n", 1)[1])
    assert data[0]["offer_id"] == offered.data["offer_id"]


async def test_search_missing_key_is_clear_tool_error(pool, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    ctx = await start_turn(pool)
    registry = ToolRegistry(pool=pool)
    hospital_tools.register(registry, pool=pool, settings=SETTINGS, clock=lambda: NOW)
    result = await registry.dispatch(ctx, "hospital_find", ARGS)
    assert result.is_error and result.text.startswith("hospital_search_unavailable:")
    assert "OPENAI_API_KEY" in result.text


def test_search_model_defaults_to_configured_openai_model(monkeypatch):
    monkeypatch.setenv("HARNESS_DATABASE_URL", "unused")
    monkeypatch.setenv("HARNESS_OPENAI_MODEL", "search-capable-model")
    monkeypatch.delenv("HARNESS_SEARCH_MODEL", raising=False)
    assert Settings.from_env().search_model == "search-capable-model"
    monkeypatch.setenv("HARNESS_SEARCH_MODEL", "another-model")
    assert Settings.from_env().search_model == "another-model"


@pytest.mark.parametrize("patch", [{"source_url": "not-a-url"}, {"phone": ""},
                                  {"hours_for_that_weekday": {"open": "18:00", "close": "09:00"}}])
def test_search_boundary_rejects_invalid_clinic_data(patch):
    with pytest.raises(ValidationError):
        SearchResult.model_validate({"clinics": [{**CLINIC.model_dump(), **patch}]})


async def test_calendar_limits_at_maximum_input_lengths(pool):
    ctx = await start_turn(pool)
    large = Clinic.model_validate({**CLINIC.model_dump(), "name": "가" * 80, "address": "나" * 500,
                                   "phone": "0" * 80, "source_url": "https://example.test/" + "a" * 1979})
    registry, _ = registry_for(pool, [large])
    offered = await registry.dispatch(ctx, "hospital_find", {**ARGS, "patient": "다" * 40, "symptom": "라" * 60})
    async with pool.acquire() as conn:
        await conn.execute("UPDATE harness.hospital_offers SET message_id=42")
    pressed = await start_turn(pool, {**CHAT, "message_id": 129, "source": "button", "text": "예약 요청", "reply_to": 42})
    result = await registry.dispatch(pressed, "booking_request", {"offer_id": offered.data["offer_id"]})
    args = result.data["calendar_create_event"]
    assert 1 <= len(args["title"]) <= 200
    assert len(args["location"]) <= 500 and len(args["description"]) <= 4000
