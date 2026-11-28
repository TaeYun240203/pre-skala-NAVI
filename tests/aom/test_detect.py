import asyncio
import json
import re
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from aom import detect
from aom.detect import Detector, passes

KST = timezone(timedelta(hours=9))
T0 = datetime(2026, 11, 28, 12, 40, tzinfo=KST)  # 토요일


def change(**over):
    call = over.pop("call", False)  # 부를지는 verdict에서 나온다
    out = {"verdict": "user_schedule" if call else "nothing_new", "kind": "none", "category": "other", "what": "",
           "evidence": [], "prompt": ""}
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


@pytest.fixture(autouse=True)
def filled():
    """conftest의 가짜 complete를 끈다. 여기서는 진짜 complete를 MockTransport로 본다."""


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("text", ["네", "음, 네.", "...", "", "ok", " 아 ! "])
def test_passes_short(text):
    assert not passes(text)


@pytest.mark.parametrize("text", ["휴강입니다", "abc", "내일 봐"])
def test_passes_long(text):
    assert passes(text)


def test_schema_first_key_verdict():
    props = detect.SCHEMA["properties"]
    # 판단에 쓰는 칸과 트리거에 실을 메모만. 나머지는 fill
    assert list(props) == ["verdict", "kind", "category", "what", "evidence", "prompt"]
    assert props["verdict"]["enum"] == list(detect.CALL_VERDICTS) + list(detect.HOLD_VERDICTS)
    assert props["kind"]["enum"] == ["none", "state", "event"]
    assert props["category"]["enum"] == ["schedule", "promise", "person", "todo", "other"]
    assert detect.SCHEMA["required"] == list(props)
    assert detect.SCHEMA["additionalProperties"] is False


def test_input_has_context(asked):
    d = Detector("김민수")
    d.add(T0, T0 + timedelta(seconds=2), "1", "다음 주 목요일은 휴강입니다")
    d.add(T0 + timedelta(seconds=3), T0 + timedelta(seconds=5), "2", "그날 만나자")
    d.moved(T0, 37.5665, 126.978)
    asked.replies = [change(kind="state", what="강의를 듣는 중"),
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


@pytest.mark.parametrize("reply", [RuntimeError("타임아웃"), change(kind="event", category="birthday"), {"verdict": "user_todo"},
                                   change(verdict="maybe")])
def test_round_failure(asked, reply):
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "그냥 잡담입니다")
    asked.replies = [reply]
    assert run(d.round()) is None
    assert d.failures == 1


def test_state_carried(asked):
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "점심 먹으러 가자")
    asked.replies = [change(kind="state", what="식당에서 점심 중"), change()]
    run(d.round())
    run(d.round())
    assert "식당에서 점심 중" in asked.inputs[1]


def go(d, t, lat, step_m, steps, every=5):
    """북쪽으로 every초마다 step_m씩 steps번 보낸다. (끝난 때, 끝난 위도, moved가 True였던 때들)"""
    hits = []
    for _ in range(steps):
        t, lat = t + timedelta(seconds=every), lat + step_m / 111195
        if d.moved(t, lat, 126.9780):
            hits.append(t)
    return t, lat, hits


def test_moved_first_jump_is_not_movement():
    """세션을 열 때 앱이 보낸 옛 자리에서 진짜 자리로 바로잡는 것은 이동이 아니다."""
    d = Detector(None)
    assert not d.moved(T0, 37.5665, 126.9780)
    assert not d.moved(T0 + timedelta(milliseconds=5), 37.4979, 127.0276)  # 약 9km
    _, _, hits = go(d, T0, 37.4979, 0, 6, every=30)
    assert hits == [] and d.mode == "stay"


def test_moved_walk_once_then_stay_once():
    """걸어서 200m: 머물던 자리를 떠날 때 한 번, 멈춰서 머물 때 한 번. 점마다 돌리지 않는다."""
    d = Detector(None)
    d.moved(T0, 37.5, 126.9780)
    t, lat, hits = go(d, T0 + timedelta(seconds=20), 37.5, 200 / 30, 30)
    assert hits == [T0 + timedelta(seconds=20 + 100)] and d.mode == "walk"  # 100m를 넘고 20초 지켜본 뒤
    assert d.stayed_s == 120
    assert "걷는 속도" in d.movement() and "120초" in d.movement()
    t, _, hits = go(d, t, lat, 0, 8, every=30)
    assert len(hits) == 1 and d.mode == "stay"
    assert "머무는 중" in d.movement()


def test_moved_ride_once_through_station_stop():
    """탈것: 탔을 때 한 번. 역에 잠깐 서도 내린 것으로 보지 않는다. 오래 서면 한 번."""
    d = Detector(None)
    d.moved(T0, 37.5, 126.9780)
    t, lat, hits = go(d, T0, 37.5, 46, 18)  # 9.2m/s로 90초
    assert hits == [T0 + timedelta(seconds=25)] and d.mode == "ride"
    t, lat, more = go(d, t + timedelta(seconds=20), lat, 46, 18)  # 20초 섰다가 다시 90초
    t, _, late = go(d, t, lat, 0, 2, every=30)
    assert more == late == [] and d.mode == "ride"
    text = d.movement()
    assert "탈것 속도" in text and "시속 33km" in text
    _, _, hits = go(d, t, lat, 0, 4, every=30)
    assert len(hits) == 1 and d.mode == "stay"


def test_moved_ride_after_stay_is_one_change():
    """머물다가 탈것으로 떠나면 걸음을 거치지 않고 한 번만 바뀐다."""
    d = Detector(None)
    d.moved(T0, 37.5, 126.9780)
    t, lat, hits = go(d, T0, 37.5, 0, 3, every=30)
    t, lat, more = go(d, t, lat, 46, 18)
    assert hits == [] and more == [t - timedelta(seconds=60)] and d.mode == "ride"


def test_moved_retries_failed_round_once():
    d = Detector(None)
    d.moved(T0, 37.5, 126.9780)
    t, lat, hits = go(d, T0, 37.5, 46, 6)
    assert len(hits) == 1
    d.failures += 1  # 그 회차가 실패했다
    t, lat, hits = go(d, t, lat, 46, 6)
    assert hits == [t - timedelta(seconds=25)]


def test_moved_ignores_one_bad_point():
    d = Detector(None)
    d.moved(T0, 37.5, 126.9780)
    assert not d.moved(T0 + timedelta(seconds=30), 37.503, 126.9780)  # 330m 튐
    assert not d.moved(T0 + timedelta(seconds=60), 37.5, 126.9780)
    assert not d.moved(T0 + timedelta(seconds=90), 37.503, 126.9780, accuracy_m=500)
    assert not d.moved(T0 + timedelta(seconds=95), 37.503, 126.9780, accuracy_m=500)
    assert d.mode == "stay"


def test_movement_round_without_speech(asked):
    """음성이 없어도 이동 분류가 바뀌면 회차가 돈다. 입력에 요약이, 변화에 그때의 시각과 위치가 실린다."""
    d = Detector(None)
    d.add(T0 - timedelta(seconds=600), T0 - timedelta(seconds=599), "1", "한참 전에 한 말")
    d.moved(T0, 37.5, 126.9780)
    t, lat, hits = go(d, T0, 37.5, 46, 6)
    assert hits == [t - timedelta(seconds=5)]
    asked.replies = [change(kind="state", what="탈것으로 이동 중")]
    c = run(d.round())
    assert "이동: [방금 바뀜] 탈것 속도로 이동 중" in asked.inputs[0] and "한참 전에 한 말" not in asked.inputs[0]
    assert c["when_start"] == c["when_end"] == t and c["location"][0] == t
    assert "이동: [바뀐 것 없음] 탈것 속도로 이동 중" in d.build_input()  # 바뀌었다는 표시는 그 회차에만


def test_location_only_when(asked):
    d = Detector(None)
    d.moved(T0, 37.5665, 126.978)
    asked.replies = [change(kind="state", what="이동 중")]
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
            return change(kind="state", what=f"상태 {len(inputs)}")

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
    out = json.dumps(change(kind="state", what="강의 중"), ensure_ascii=False)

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
    assert b["service_tier"] == "priority"  # 판단만 빠른 등급으로 부른다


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


@pytest.mark.parametrize("kind,category,call,called", [
    ("event", "schedule", True, True),
    ("event", "promise", True, True),
    ("event", "todo", True, True),
    ("event", "person", True, False),
    ("event", "other", True, False),
    ("state", "other", True, True),
    ("state", "other", False, False),
    ("event", "todo", False, False),
])
def test_gate(kind, category, call, called):
    out = detect.gate(change(call=call, kind=kind, category=category) | {"reason": "", "call": call})
    assert out["called"] is called
    in_mvp = kind == "state" or category in detect.MVP_CATEGORIES
    assert out["reason"] == ("" if in_mvp else "MVP 기준 밖")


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
            return change(kind="state", what="상태")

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
    same = dict(call=True, kind="event", category="schedule", what="11월 27일(금) 16시 회의")
    asked.replies = [change(**same), change(**same), change(**same | {"category": "todo", "what": "오래된 일"})]
    assert run(d.round())["called"] is True
    second = run(d.round())
    assert (second["called"], second["reason"]) == (False, detect.ALREADY_CALLED)
    assert run(d.round())["called"] is True  # 30분 지난 일은 다시 부를 수 있다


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


def test_round_logs_latency(asked, caplog):
    """변화가 없는 회차도 지연을 남긴다 (속도 측정). e2e는 발화 끝 프레임을 받은 때부터 잰다."""
    caplog.set_level("INFO", logger="aom")
    asked.replies = [change()]
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "오늘 날씨가 좋네요", stt_ms=600, heard=time.perf_counter() - 0.6)
    assert run(d.round()) is None
    m = re.search(r"round kind=none detect_ms=(\d+) e2e_ms=(\d+)", caplog.text)
    assert m and int(m[2]) >= 600


def test_ask_stops_at_none(monkeypatch):
    """kind가 none으로 정해지면 빈 칸을 끝까지 받지 않고 바로 끝낸다 (회차가 짧아져 다음 문장이 덜 기다린다)."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")

    def handler(request):
        body = sse(
            {"type": "response.output_text.delta", "delta": '{"verdict":"not_decided","kind":"no'},
            {"type": "response.output_text.delta", "delta": 'ne","category":"ot'},  # completed는 오지 않았다
        )
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(detect, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert run(detect.ask("입력")) == change()


def test_ask_none_inside_text_is_not_cut(monkeypatch):
    """글 칸 안에 "kind":"none"이 적혀 있어도 사건은 끝까지 받는다."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    out = json.dumps(change(call=True, kind="event", category="todo", what='누가 "kind":"none"이라고 말했다'),
                     ensure_ascii=False, separators=(",", ":"))

    def handler(request):
        body = sse({"type": "response.output_text.delta", "delta": out}, {"type": "response.completed"})
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(detect, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert run(detect.ask("입력"))["kind"] == "event"


def test_round_blank_until_filled(asked):
    """회차는 판단 칸과 메모만 받는다. 나머지는 빈 값이고, 사건에만 채울 때 쓸 입력을 붙인다. 메모는 부른 일에만 남긴다."""
    d = Detector(None)
    d.add(T0, T0 + timedelta(seconds=1), "1", "다음 주 목요일은 휴강입니다")
    asked.replies = [change(call=True, kind="event", category="schedule", what="12월 3일(목) 휴강", evidence=[1],
                            prompt="가" * 2100),
                     change(kind="event", category="person", what="민지 소개", evidence=[1], prompt="쓰지 않을 메모"),
                     change(kind="state", what="강의를 듣는 중")]
    c = run(d.round())
    assert all(c[k] == "" for k in detect.FILL_SCHEMA["properties"]) and c["prompt"] == "가" * 2000
    assert c["input"] == asked.inputs[0]
    quiet = run(d.round())
    assert (quiet["called"], quiet["prompt"], quiet["input"]) == (False, "", asked.inputs[1])
    state = run(d.round())
    assert state["current_state"] == "강의를 듣는 중" and "input" not in state


def fill_change():
    return {"event_id": "e_1", "category": "schedule", "what": "12월 3일(목) 휴강", "evidence": [1],
            "called": True, "stage_ms": {}, **{k: "" for k in detect.FILL_SCHEMA["properties"]}}


def test_fill(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    seen = {}
    out = {"who": "교수", "where": "강의실", "how": "", "why": "", "detail": "",
           "current_state": "강의를 듣는 중"}

    def handler(request):
        seen["body"] = json.loads(request.content)
        body = sse({"type": "response.output_text.delta", "delta": json.dumps(out, ensure_ascii=False)},
                   {"type": "response.completed"})
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(detect, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    c = fill_change()
    run(detect.fill(c, "회차 입력"))
    b = seen["body"]
    assert b["text"]["format"]["schema"] == detect.FILL_SCHEMA and b["instructions"] == detect.FILL_INSTRUCTIONS
    assert b["input"].startswith("회차 입력") and "schedule: 12월 3일(목) 휴강" in b["input"]
    assert {k: c[k] for k in out} == out
    assert isinstance(c["stage_ms"]["fill"], int)
    assert "service_tier" not in b  # 채우기는 급하지 않다. 보통 등급
    assert "비서를 불렀다" in b["input"]
    quiet = fill_change() | {"called": False, "reason": detect.OUT_OF_MVP}
    run(detect.fill(quiet, "회차 입력"))  # 부르지 않은 사건도 채운다. 까닭은 판정에서 정해져 채우지 않는다
    assert "비서를 부르지 않았다" in seen["body"]["input"]
    assert (quiet["who"], quiet["reason"]) == ("교수", detect.OUT_OF_MVP)


def test_fill_failure_keeps_blank(monkeypatch):
    """채우기는 트리거 뒤의 일이다. 실패해도 예외를 내지 않고 빈 칸으로 둔다."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    handler = lambda request: httpx.Response(500, text="boom")  # noqa: E731
    monkeypatch.setattr(detect, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    c = fill_change()
    run(detect.fill(c, "회차 입력"))
    assert c["who"] == "" and "fill" not in c["stage_ms"]


def wake(*texts, gap=1):
    d, out, t = Detector("수찬"), [], T0
    for text in texts:
        d.add(t, t + timedelta(seconds=1), "1", text)
        out.append(d.wake())
        t += timedelta(seconds=1 + gap)
    return d, out


@pytest.mark.parametrize("text,said", [
    ("나비야, 내일 알람 뭐 있어?", "내일 알람 뭐 있어?"),
    ("나비 야 방금 뭐 들었어", "방금 뭐 들었어"),
    ("Navi야 내일 3시에 회의 잡아 줘", "내일 3시에 회의 잡아 줘"),
    ("저기 내비야, 이 사람 알람 다 지워.", "저기 이 사람 알람 다 지워."),
])
def test_wake_calls_without_llm(text, said):
    d, (c,) = wake(text)
    assert c["called"] and c["kind"] == "event" and c["what"] == f"호명: {said}" and c["evidence"] == [1]
    assert c["prompt"] == detect.WAKE_MEMO and "input" not in c  # 채우기 호출도 없다
    assert d.recent[-1][1:] == ("other", c["what"], True)


@pytest.mark.parametrize("text", ["나비가 날아가네요", "다음 주 수요일은 휴강입니다", "내비게이션 켜 줘",
                                  "내비 아직 안 켰어?", "그거 나비 아니고 나방이야", "내비 아까부터 이상해", "나비야말로 예쁘지"])
def test_wake_ignores_other_speech(text):
    assert wake(text)[1] == [None]


def test_wake_name_only_takes_next_sentence():
    _, (first, second) = wake("나비야.", "내일 알람 꺼 줘")
    assert first is None and second["what"] == "호명: 내일 알람 꺼 줘" and second["evidence"] == [2]


def test_wake_name_only_expires():
    assert wake("나비야.", "오늘 날씨 좋네요", gap=detect.WAKE_FOLLOW_S + 1)[1] == [None, None]
