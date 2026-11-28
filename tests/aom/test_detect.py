import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from aom import detect
from aom.detect import Detector, passes

KST = timezone(timedelta(hours=9))
T0 = datetime(2026, 11, 28, 12, 40, tzinfo=KST)  # 토요일


def change(**over):
    out = {
        "call": False, "kind": "none", "category": "other", "question": False, "moment": "none", "reason": "", "who": "", "where": "",
        "what": "", "how": "", "why": "", "detail": "", "current_state": "", "evidence": [], "prompt": "",
    }
    out.update(over)
    return out


@pytest.fixture
def asked(monkeypatch):
    """detect.ask를 바꿔 끼운다. replies에 넣은 순서대로 돌려주고, 받은 입력은 inputs에 남는다."""

    class Fake:
        def __init__(self):
            self.replies, self.inputs = [], []

        async def __call__(self, user_input):
            self.inputs.append(user_input)
            r = self.replies.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

    fake = Fake()
    monkeypatch.setattr(detect, "ask", fake)
    return fake


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("text", ["네", "음, 네.", "...", "", "ok", " 아 ! "])
def test_passes_short(text):
    assert not passes(text)


@pytest.mark.parametrize("text", ["휴강입니다", "abc", "내일 봐"])
def test_passes_long(text):
    assert passes(text)


def test_schema_first_key_call():
    props = detect.SCHEMA["properties"]
    assert list(props)[0] == "call"
    assert props["kind"]["enum"] == ["none", "state", "event"]
    assert props["category"]["enum"] == ["schedule", "promise", "person", "todo", "interest", "care", "other"]
    assert detect.SCHEMA["required"] == list(props)
    assert detect.SCHEMA["additionalProperties"] is False


def test_input_has_context(asked):
    d = Detector("김민수")
    d.add(T0, T0 + timedelta(seconds=2), "1", "다음 주 목요일은 휴강입니다")
    d.add(T0 + timedelta(seconds=3), T0 + timedelta(seconds=5), "2", "그날 만나자")
    d.moved(T0, 37.5665, 126.978)
    asked.replies = [change(kind="state", current_state="강의를 듣는 중"),
                     change(call=True, kind="event", category="schedule", what="12월 3일 휴강", evidence=[1])]
    run(d.round())
    run(d.round())
    text = asked.inputs[1]
    for part in ("[1]", "[2]", "화자 1", "다음 주 목요일은 휴강입니다", "강의를 듣는 중",
                 "37.5665", "126.978", "토요일", "김민수"):
        assert part in text
    assert "12월 3일 휴강" not in asked.inputs[0]


def test_recent_events_listed(asked):
    """부르지 않은 사건도 넣어야 다음 회차에 같은 사건을 다시 내지 않는다."""
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=2), "1", "다음 주 목요일은 휴강입니다")
    asked.replies = [change(call=True, kind="event", category="schedule", what="12월 3일 휴강", evidence=[1]),
                     change(kind="event", category="person", what="민지는 SK AX 다님", evidence=[1]),
                     change()]
    run(d.round())
    run(d.round())
    run(d.round())
    assert "schedule: 12월 3일 휴강 (부름)" in asked.inputs[2]
    assert "person: 민지는 SK AX 다님 (안 부름)" in asked.inputs[2]


def test_window_drops_old(asked):
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "아주 오래된 말")
    d.add(T0 + timedelta(seconds=182), T0 + timedelta(seconds=183), "1", "지금 하는 말")
    asked.replies = [change()]
    run(d.round())
    assert "아주 오래된 말" not in asked.inputs[0]
    assert "[2]" in asked.inputs[0]


def test_round_event_when(asked):
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "안녕하세요 여러분")
    d.add(T0 + timedelta(seconds=4), T0 + timedelta(seconds=6), "1", "다음 주 목요일은 휴강입니다")
    asked.replies = [change(call=True, kind="event", category="schedule", evidence=[2])]
    c = run(d.round())
    assert (c["when_start"], c["when_end"]) == (T0 + timedelta(seconds=4), T0 + timedelta(seconds=6))


def test_round_when_without_evidence(asked):
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "첫 문장입니다")
    d.add(T0 + timedelta(seconds=4), T0 + timedelta(seconds=6), "1", "마지막 문장")
    asked.replies = [change(kind="event", category="todo", evidence=[99])]
    c = run(d.round())
    assert (c["when_start"], c["when_end"]) == (T0 + timedelta(seconds=4), T0 + timedelta(seconds=6))


def test_round_none(asked):
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "그냥 잡담입니다")
    asked.replies = [change()]
    assert run(d.round()) is None


@pytest.mark.parametrize("reply", [RuntimeError("타임아웃"), change(kind="event", category="birthday"), {"call": True}])
def test_round_failure(asked, reply):
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "그냥 잡담입니다")
    asked.replies = [reply]
    assert run(d.round()) is None
    assert d.failures == 1


def test_state_carried(asked):
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "점심 먹으러 가자")
    asked.replies = [change(kind="state", current_state="식당에서 점심 중"), change()]
    run(d.round())
    run(d.round())
    assert "식당에서 점심 중" in asked.inputs[1]


def test_moved(asked):
    d = Detector(None)
    assert not d.moved(T0, 37.5665, 126.9780)  # 첫 위치는 기준점
    d.add(T0, T0 + timedelta(seconds=1), "1", "출발합니다")
    asked.replies = [change()]
    run(d.round())  # 이 회차의 위치가 기준
    assert not d.moved(T0 + timedelta(seconds=30), 37.5669, 126.9780)  # 약 45m
    assert d.moved(T0 + timedelta(seconds=60), 37.5680, 126.9780)  # 약 167m


def test_location_only_when(asked):
    d = Detector(None)
    d.moved(T0, 37.5665, 126.978)
    asked.replies = [change(kind="state", current_state="이동 중")]
    c = run(d.round())
    assert c["when_start"] == c["when_end"] == T0


def test_poke_batches(monkeypatch):
    inputs, changes = [], []

    async def on_change(c):
        changes.append(c)

    async def scenario():
        gate = asyncio.Event()

        async def slow_ask(user_input):
            inputs.append(user_input)
            await gate.wait()
            return change(kind="state", current_state=f"상태 {len(inputs)}")

        monkeypatch.setattr(detect, "ask", slow_ask)
        d = Detector(None, on_change)
        d.add(T0, T0 + timedelta(seconds=1), "1", "첫 문장입니다")
        d.poke()
        await asyncio.sleep(0)
        for i in range(3):  # 도는 동안 들어온 문장 셋 → 다음 회차 한 번
            d.add(T0 + timedelta(seconds=2 + i), T0 + timedelta(seconds=3 + i), "1", f"다음 문장 {i}")
            d.poke()
        gate.set()
        await d.drain(1)

    run(scenario())
    assert len(inputs) == 2
    assert "다음 문장 2" in inputs[1]
    assert [c["current_state"] for c in changes] == ["상태 1", "상태 2"]


def sse(*events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n" for e in events)


def test_ask_sse(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    seen = {}
    out = json.dumps(change(kind="state", current_state="강의 중"), ensure_ascii=False)

    def handler(request):
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        body = sse(
            {"type": "response.created"},
            {"type": "response.output_text.delta", "delta": out[:10]},
            {"type": "response.output_text.delta", "delta": out[10:]},
            {"type": "response.completed"},
        )
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(detect, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert run(detect.ask("입력")) == json.loads(out)
    b = seen["body"]
    assert seen["auth"] == "Bearer sk-test"
    assert (b["model"], b["reasoning"], b["stream"], b["input"]) == ("gpt-6-luna", {"effort": "none"}, True, "입력")
    assert b["text"]["format"]["type"] == "json_schema" and b["text"]["format"]["strict"] is True
    assert b["text"]["format"]["schema"] == detect.SCHEMA


def test_ask_error_status(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    handler = lambda request: httpx.Response(500, text="boom")  # noqa: E731
    monkeypatch.setattr(detect, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(Exception):
        run(detect.ask("입력"))


def test_ask_timeout(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(detect, "LLM_TIMEOUT_S", 0.1)

    async def handler(request):
        await asyncio.sleep(1)
        return httpx.Response(200, text="")

    monkeypatch.setattr(detect, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(TimeoutError):
        run(detect.ask("입력"))


def test_warm_without_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    async def no_key(key):
        return None

    monkeypatch.setattr(detect.db, "get_config", no_key)

    async def boom(user_input):
        raise AssertionError("키 없으면 부르지 않는다")

    monkeypatch.setattr(detect, "ask", boom)
    run(detect.warm())


@pytest.mark.parametrize("kind,category,call,question,called", [
    ("event", "schedule", True, False, True),
    ("event", "promise", True, False, True),
    ("event", "todo", True, False, True),
    ("event", "interest", True, False, True),
    ("event", "care", True, False, True),
    ("event", "interest", False, False, False),
    ("event", "care", False, False, False),
    ("event", "person", True, False, True),
    ("event", "other", True, False, False),
    ("state", "other", True, False, False),
    ("event", "todo", False, False, False),
    ("event", "other", True, True, True),
    ("event", "other", False, True, False),
    ("state", "other", True, True, False),
])
def test_gate(kind, category, call, question, called):
    out = detect.gate(change(call=call, kind=kind, category=category, question=question, reason="모델 까닭", prompt="메모"))
    assert out["called"] is called
    assert out["prompt"] == ("메모" if called else "")
    passed = kind == "event" and (category in detect.MVP_CATEGORIES or category == "person" or question)
    assert out["reason"] == ("모델 까닭" if passed else "MVP 기준 밖")


def test_prompt_cut(caplog):
    out = detect.gate(change(call=True, kind="event", category="todo", prompt="가" * 2001))
    assert out["prompt"] == "가" * 2000
    assert "2001" in caplog.text


def test_round_stage_ms(monkeypatch):
    async def slow(user_input):
        await asyncio.sleep(0.05)
        return change(call=True, kind="event", category="schedule", evidence=[1])

    monkeypatch.setattr(detect, "ask", slow)
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "다음 주 목요일 휴강", stt_ms=700)
    c = run(d.round())
    assert c["called"] is True
    assert c["stage_ms"]["stt"] == 700 and c["stage_ms"]["gate"] == 0
    assert c["stage_ms"]["detect"] >= 50


def test_detect_includes_wait(monkeypatch):
    """도는 회차 때문에 기다린 시간도 다음 회차 detect에 들어간다 (A-8 5.2)."""
    changes = []

    async def on_change(c):
        changes.append(c)

    async def scenario():
        async def slow(user_input):
            await asyncio.sleep(0.1)
            return change(kind="state", current_state="상태")

        monkeypatch.setattr(detect, "ask", slow)
        d = Detector(None, on_change)
        d.add(T0, T0 + timedelta(seconds=1), "1", "첫 문장입니다")
        d.poke()
        await asyncio.sleep(0.01)
        d.add(T0 + timedelta(seconds=2), T0 + timedelta(seconds=3), "1", "둘째 문장")
        d.poke()  # 앞 회차가 약 0.09초 더 돈다
        await d.drain(1)

    run(scenario())
    assert changes[1]["stage_ms"]["detect"] >= 180


def test_carried_from_db_values(asked):
    d = Detector(None, state="강의를 듣는 중", state_at=T0 - timedelta(hours=2),
                 recent=[(T0 - timedelta(minutes=5), "schedule", "12월 3일 휴강", True)])
    d.add(T0, T0 + timedelta(seconds=1), "1", "그날 뭐 하지")
    asked.replies = [change(kind="event", category="person", what="민지 소개")]
    c = run(d.round())
    text = asked.inputs[0]
    assert "강의를 듣는 중 (11-28 10:40)" in text
    assert "schedule: 12월 3일 휴강 (부름)" in text
    run_input = d.recent[-1]
    assert run_input[1:] == ("person", "민지 소개", False) and c["called"] is False


def test_same_call_not_repeated(asked):
    """30분 안에 category·what이 똑같은 일을 이미 불렀으면 서버가 막는다 (A-2 4절)."""
    d = Detector(None, recent=[(T0 - timedelta(minutes=40), "todo", "오래된 일", True)])
    d.add(T0, T0 + timedelta(seconds=1), "1", "16시 회의로 바뀌었어요")
    same = dict(call=True, kind="event", category="schedule", what="11월 27일(금) 16시 회의", prompt="메모")
    asked.replies = [change(**same), change(**same), change(**same | {"category": "todo", "what": "오래된 일"})]
    assert run(d.round())["called"] is True
    second = run(d.round())
    assert (second["called"], second["reason"], second["prompt"]) == (False, detect.ALREADY_CALLED, "")
    assert run(d.round())["called"] is True  # 30분 지난 일은 다시 부를 수 있다


def test_same_question_called_again(asked):
    """앞 질문과 30초 안에 이어진 질문은 막고, 그보다 지나 다시 물으면 30분 안이어도 또 부른다."""
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "아 내일 몇 시였더라")
    same = dict(call=True, kind="event", category="schedule", question=True, what="유저가 내일 일정 시각을 물었다", prompt="메모")
    asked.replies = [change(**same, evidence=[1]), change(**same, evidence=[2]), change(**same, evidence=[3])]
    assert run(d.round())["called"] is True
    d.add(T0 + timedelta(seconds=5), T0 + timedelta(seconds=6), "1", "아침이었나 오후였나")
    again = run(d.round())
    assert (again["called"], again["reason"], again["prompt"]) == (False, detect.ALREADY_ASKED, "")
    d.add(T0 + timedelta(seconds=60), T0 + timedelta(seconds=61), "1", "내일 몇 시였지")
    assert run(d.round())["called"] is True


def test_round_location(asked):
    """트리거에 실을 위치 = when_end와 같거나 이른 마지막 위치 (A-8 2.8)."""
    asked.replies = [change(kind="event", category="schedule", evidence=[1]),
                     change(kind="event", category="todo", what="다른 일", evidence=[1])]
    d = Detector(None)
    d.add(T0 + timedelta(seconds=5), T0 + timedelta(seconds=10), "1", "다음 주 목요일 휴강")
    assert run(d.round())["location"] is None
    d.moved(T0, 37.5, 127.0)
    d.moved(T0 + timedelta(seconds=10), 37.6, 127.1)
    d.moved(T0 + timedelta(seconds=11), 37.7, 127.2)  # when_end 뒤
    assert run(d.round())["location"] == (T0 + timedelta(seconds=10), 37.6, 127.1)


@pytest.mark.parametrize("lat,expected", [(37.5669, True), (37.5680, False)])
def test_input_near_address(lat, expected):
    d = Detector(None)
    d.address = (37.5665, 126.978, "서울특별시 중구")
    d.moved(T0, lat, 126.978)
    assert (", 주소 서울특별시 중구" in d.build_input()) is expected


@pytest.mark.parametrize("lat,expected", [(37.5669, "서울특별시 중구"), (37.5680, None)])
def test_round_address_for_event_location(asked, lat, expected):
    d = Detector(None)
    d.address = (37.5665, 126.978, "서울특별시 중구")
    d.add(T0, T0 + timedelta(seconds=1), "1", "내일 약속 있어")
    d.moved(T0, lat, 126.978)
    d.moved(T0 + timedelta(seconds=2), 38.0, 127.0)
    asked.replies = [change(kind="event", category="promise", evidence=[1])]
    assert run(d.round())["address"] == expected


@pytest.mark.parametrize("moment,call,called", [
    ("leave", True, True), ("board", True, True), ("start", True, True), ("end", True, True),
    ("arrive", True, False), ("none", True, False), ("leave", False, False),
])
def test_gate_state_moments(moment, call, called):
    out = detect.gate(change(call=call, kind="state", moment=moment, prompt="메모"))
    assert out["called"] is called
    assert out["reason"] == ("" if moment in detect.CALLED_MOMENTS else "MVP 기준 밖")


def test_same_moment_not_repeated(asked):
    """같은 순간(예: 출발)을 10분 안에 다시 내면 막고, 다른 순간은 부른다."""
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "다녀오겠습니다")
    leave = dict(call=True, kind="state", moment="leave", current_state="집을 나섬", prompt="메모", evidence=[1])
    asked.replies = [change(**leave), change(**leave | {"current_state": "집 앞"}),
                     change(call=True, kind="state", moment="board", current_state="버스 탑승", prompt="메모", evidence=[1])]
    assert run(d.round())["called"] is True
    again = run(d.round())
    assert (again["called"], again["reason"]) == (False, detect.ALREADY_MOMENT)
    assert run(d.round())["called"] is True
