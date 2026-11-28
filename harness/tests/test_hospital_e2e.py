import json
from functools import partial

import test_e2e
from harness import hospital_tools
from harness.app import create_app
from test_e2e import STOP, script, stack, use  # noqa: F401
from test_hospital_tools import ARGS, CLINIC, DAY
from test_turn import AOM, NOW


async def test_care_turn_registers_calendar_request_without_button(pool, script, monkeypatch):
    async def search(address, department, symptom, day, *, settings):
        return [CLINIC]

    monkeypatch.setattr(hospital_tools, "search_clinics", search)
    monkeypatch.setattr(test_e2e, "create_app", partial(create_app, clock=lambda: NOW))
    args = {"title": "[예약 요청] 느티정형외과 · 어머니 발목", "start": f"{DAY}T13:00:00+09:00",
            "end": f"{DAY}T13:30:00+09:00", "all_day": False, "location": CLINIC.address,
            "description": f"전화: {CLINIC.phone}\n병원에 전화해 예약을 확정해 주세요\n출처: {CLINIC.source_url}"}
    script([use("hospital_find", **ARGS, preferred_time="13:00"), use("calendar_create_event", **args),
            use("send_chat", text="예약 요청을 캘린더에 넣어 뒀어요. 병원에 전화해 예약을 확정해 주세요.", buttons=["취소", "다른 시간"]), STOP])
    async with stack() as s:
        response = await s.trigger("u_1", {**AOM, "category": "care"})
        await s.settle("u_1")
        [message] = await s.messages("u_1")
        async with pool.acquire() as conn:
            offer = await conn.fetchrow("SELECT * FROM harness.hospital_offers")
            run = await conn.fetchrow("SELECT tool_calls FROM harness.runs WHERE $1=ANY(trigger_ids)", response.json()["trigger_id"])
        assert response.status_code == 202
        assert offer["message_id"] == message["id"]
        calls = json.loads(run["tool_calls"])
        assert [(entry["name"], entry["ok"]) for entry in calls] == [("hospital_find", True), ("calendar_create_event", True), ("send_chat", True)]
        tool_messages = [item for item in s.app.state.llm.requests[-1]["messages"] if item["role"] == "tool"]
        assert json.loads(tool_messages[0]["content"][0]["text"])["calendar_create_event"] == args
        created = json.loads(tool_messages[1]["content"][0]["text"])
        assert created["title"] == args["title"] and created["start"] == args["start"]
