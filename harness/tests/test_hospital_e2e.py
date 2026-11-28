import json
from functools import partial

import test_e2e
from harness import hospital_tools
from harness.app import create_app
from test_e2e import STOP, script, stack, use  # noqa: F401
from test_hospital_tools import ARGS, CLINIC, DAY
from test_turn import AOM, CHAT, NOW, call, reply


async def test_care_proposal_button_to_calendar_and_reply(pool, script, monkeypatch):
    async def search(address, department, symptom, day, *, settings):
        return [CLINIC]

    monkeypatch.setattr(hospital_tools, "search_clinics", search)
    monkeypatch.setattr(test_e2e, "create_app", partial(create_app, clock=lambda: NOW))
    script([use("hospital_find", **ARGS, preferred_time="13:00"),
            use("send_chat", text="다음 주 수요일 오후 1시, 느티정형외과에 예약 요청할까요?", buttons=["예약 요청", "다른 시간"]), STOP])
    async with stack() as s:
        response = await s.trigger("u_1", {**AOM, "category": "care"})
        await s.settle("u_1")
        [message] = await s.messages("u_1")
        async with pool.acquire() as conn:
            offer = await conn.fetchrow("SELECT * FROM harness.hospital_offers")
        assert response.status_code == 202
        assert offer["status"] == "proposed" and offer["message_id"] == message["id"]
        args = {"title": "[예약 요청] 느티정형외과 · 어머니 발목", "start": f"{DAY}T13:00:00+09:00",
                "end": f"{DAY}T13:30:00+09:00", "all_day": False, "location": CLINIC.address,
                "description": f"전화: {CLINIC.phone}\n병원에 전화해 예약을 확정해 주세요\n출처: {CLINIC.source_url}"}
        s.app.state.llm._replies.extend([
            reply(call("booking_request", offer_id=offer["offer_id"])),
            reply(call("calendar_create_event", **args)),
            reply(call("send_chat", text="예약 요청으로 등록했어요. 병원에 전화해 예약을 확정해 주세요.")), reply(),
        ])
        pressed = (await s.chat.post("/_test/user_message", json={"user_id": "u_1", "source": "button",
                    "text": "예약 요청", "reply_to": message["id"], "at": NOW.isoformat()})).json()
        response = await s.trigger("u_1", {**CHAT, "message_id": pressed["id"], "source": "button", "text": "예약 요청", "reply_to": message["id"]})
        await s.settle("u_1")
        messages = await s.messages("u_1")
        async with pool.acquire() as conn:
            run = await conn.fetchrow("SELECT tool_calls FROM harness.runs WHERE $1=ANY(trigger_ids)", response.json()["trigger_id"])
        calls = json.loads(run["tool_calls"])
        assert [(entry["name"], entry["ok"]) for entry in calls] == [("booking_request", True), ("calendar_create_event", True), ("send_chat", True)]
        tool_messages = [item for item in s.app.state.llm.requests[-1]["messages"] if item["role"] == "tool"]
        requested = json.loads(tool_messages[0]["content"][0]["text"])
        assert requested["calendar_create_event"] == args
        created = json.loads(tool_messages[1]["content"][0]["text"])
        assert created["title"] == args["title"] and created["start"] == args["start"]
        assert len([m for m in messages if m["role"] == "agent"]) == 2
