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
        "call": False, "kind": "none", "category": "other", "reason": "", "who": "", "where": "",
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
    assert props["category"]["enum"] == ["schedule", "promise", "person", "todo", "other"]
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
