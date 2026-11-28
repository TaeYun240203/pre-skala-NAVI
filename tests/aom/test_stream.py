import asyncio
import io
import json
import time
import uuid
import wave
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aom import detect, routes, stt
from aom.stt import STT_NAME, Sentence, SttError
from main import app

URL = "/aom/v1/stream"
FRAME = 3200  # 0.1초


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("AOM_WS_TOKEN", "test-token")


class FakeStt:
    """Soniox 대신. emit은 (받은 바이트 수, 문장), on_finish는 finish 때 나올 문장."""

    def __init__(self):
        self.audio = bytearray()
        self.emit = []
        self.on_finish = []
        self.fail = False
        self.queue = asyncio.Queue()

    async def send(self, data):
        if self.fail:
            raise SttError("끊김")
        self.audio += data
        while self.emit and self.emit[0][0] <= len(self.audio):
            await self.queue.put(self.emit.pop(0)[1])

    async def finish(self):
        for s in self.on_finish:
            await self.queue.put(s)
        await self.queue.put(None)

    async def sentences(self):
        if self.fail:
            raise SttError("끊김")
        while (s := await self.queue.get()) is not None:
            yield s


@pytest.fixture(autouse=True)
def fake_stt(monkeypatch):
    fake = FakeStt()

    async def open_fake(user_name=None):
        fake.user_name = user_name
        return fake

    monkeypatch.setattr(stt, "open_stt", open_fake)
    return fake


@pytest.fixture(autouse=True)
def fake_ask(monkeypatch):
    """detect.ask 대신. replies가 비면 변화 없음."""

    class Fake:
        def __init__(self):
            self.replies, self.inputs = [], []

        async def __call__(self, user_input):
            self.inputs.append(user_input)
            return self.replies.pop(0) if self.replies else no_change()

    fake = Fake()
    monkeypatch.setattr(detect, "ask", fake)
    return fake


def no_change(**over):
    call = over.pop("call", False)  # 부를지는 verdict에서 나온다
    out = {k: "" for k in detect.SCHEMA["properties"]}
    out.update(verdict="user_schedule" if call else "nothing_new", kind="none", category="other", evidence=[])
    out.update(over)
    return out


@pytest.fixture
def client(db_url):
    return TestClient(app)


def start_msg(**over):
    msg = {
        "type": "start",
        "v": 1,
        "token": "test-token",
        "user_id": "u_1",
        "device_id": "iphone-1",
        "session_id": str(uuid.uuid4()),
        "started_at": "2026-11-28T12:40:00.000+09:00",
        "audio": {"encoding": "pcm_s16le", "sample_rate": 16000, "channels": 1},
    }
    msg.update(over)
    return msg


def silent_wav_pcm(seconds):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * int(16000 * seconds))
    buf.seek(0)
    with wave.open(buf, "rb") as r:
        return r.readframes(r.getnframes())


def expect_close(ws, code, error=None):
    if error:
        msg = ws.receive_json()
        assert (msg["type"], msg["code"]) == ("error", error)
    with pytest.raises(WebSocketDisconnect) as e:
        ws.receive_json()
    assert e.value.code == code


def open_session(ws, **over):
    msg = start_msg(**over)
    ws.send_json(msg)
    assert ws.receive_json() == {"type": "ready", "session_id": msg["session_id"]}
    return msg["session_id"]


def session_row(query, sid):
    [row] = query("select ended_at - started_at, end_reason, received_at from aom.sessions where session_id = %s", sid)
    return row


def test_ready_and_clock(client, query):
    pcm = silent_wav_pcm(2.5)
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        ws.send_json({"type": "location", "at": "2026-11-28T12:40:01.000+09:00", "lat": 37.4021, "lng": 127.1086})
        for i in range(0, len(pcm), FRAME):
            ws.send_bytes(pcm[i : i + FRAME])
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)
    duration, reason, received = session_row(query, sid)
    assert duration == timedelta(seconds=2.5)
    assert reason == "stop"
    assert received is not None
    assert query("select lat, lng from aom.locations where session_id = %s", sid) == [(37.4021, 127.1086)]


def test_bad_token(client, query):
    with client.websocket_connect(URL) as ws:
        ws.send_json(start_msg(token="wrong"))
        expect_close(ws, 1008, "unauthorized")
    assert query("select count(*) from aom.sessions") == [(0,)]


def test_bad_audio(client):
    with client.websocket_connect(URL) as ws:
        ws.send_json(start_msg(audio={"encoding": "pcm_s16le", "sample_rate": 48000, "channels": 1}))
        expect_close(ws, 1003, "unsupported_audio")


def test_start_missing_field(client):
    msg = start_msg()
    del msg["device_id"]
    with client.websocket_connect(URL) as ws:
        ws.send_json(msg)
        expect_close(ws, 1008, "bad_start")


def test_first_not_start(client):
    with client.websocket_connect(URL) as ws:
        ws.send_bytes(b"\x00" * FRAME)
        expect_close(ws, 1008, "bad_start")


@pytest.mark.parametrize(
    "over",
    [
        {"started_at": "2026-11-28T12:40:00.000"},
        {"started_at": "yesterday"},
        {"session_id": "abc"},
    ],
)
def test_start_bad_fields(client, over):
    with client.websocket_connect(URL) as ws:
        ws.send_json(start_msg(**over))
        expect_close(ws, 1008, "bad_start")


def test_start_timeout(client, monkeypatch):
    monkeypatch.setattr(routes, "START_TIMEOUT_S", 0.2)
    with client.websocket_connect(URL) as ws:
        expect_close(ws, 1008)  # error 없이 닫기만: 앱은 bad_start를 받으면 다시 붙지 않는다 (PR #7 앱 담당)


def test_idle_timeout(client, query, monkeypatch):
    monkeypatch.setattr(routes, "IDLE_TIMEOUT_S", 0.2)
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        expect_close(ws, 1001)
    assert session_row(query, sid)[1] == "timeout"


@pytest.mark.parametrize("frame", ["not json", '{"type": "dance"}', '{"type": "location", "lat": 1}'])
def test_invalid_message_after_ready(client, query, frame):
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        ws.send_text(frame)
        expect_close(ws, 1003, "invalid_message")
    assert session_row(query, sid)[1] == "error"


def test_oversize_binary(client, query):
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        ws.send_bytes(b"\x00" * 65537)
        expect_close(ws, 1009)
    assert session_row(query, sid)[1] == "error"


def test_odd_frame_counted(client, query):
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        ws.send_bytes(b"\x00" * 3201)
        ws.send_bytes(b"\x00" * 31999)
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)
    assert session_row(query, sid)[0] == timedelta(seconds=1.1)


def test_abrupt_disconnect_marks_error(client, query):
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        ws.send_bytes(b"\x00" * 32000)
        ws.close()
        # TestClient는 with를 나갈 때 앱을 취소한다. 실제 서버처럼 끊김 처리를 마칠 때까지 기다린다
        for _ in range(50):
            if session_row(query, sid)[1]:
                break
            time.sleep(0.05)
    duration, reason, _ = session_row(query, sid)
    assert reason == "error"
    assert duration == timedelta(seconds=1)


def test_duplicate_session_id_internal(client):
    sid = str(uuid.uuid4())
    with client.websocket_connect(URL) as ws:
        open_session(ws, session_id=sid)
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)
    with client.websocket_connect(URL) as ws:
        ws.send_json(start_msg(session_id=sid))
        expect_close(ws, 1011, "internal")


def test_unknown_start_fields_ignored(client):
    with client.websocket_connect(URL) as ws:
        open_session(ws, user_name="김민수")
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)


def test_audio_forwarded_to_stt(client, fake_stt):
    pcm = silent_wav_pcm(1)
    with client.websocket_connect(URL) as ws:
        open_session(ws)
        for i in range(0, len(pcm), FRAME):
            ws.send_bytes(pcm[i : i + FRAME])
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)
    assert bytes(fake_stt.audio) == pcm


def test_transcript_sent_and_saved(client, fake_stt, query):
    fake_stt.emit = [(FRAME, Sentence("내일 회의 있어요", 500, 1500, "1"))]
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        ws.send_bytes(bytes(FRAME))
        assert ws.receive_json() == {
            "type": "transcript",
            "text": "내일 회의 있어요",
            "start": "2026-11-28T12:40:00.500+09:00",
            "end": "2026-11-28T12:40:01.500+09:00",
        }
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)
    rows = query(
        'select t.text, t.speaker, t.stt, t.device_id, t.start - s.started_at, t."end" - s.started_at'
        " from aom.transcripts t join aom.sessions s using (session_id) where session_id = %s",
        sid,
    )
    assert rows == [("내일 회의 있어요", "1", STT_NAME, "iphone-1", timedelta(seconds=0.5), timedelta(seconds=1.5))]


def test_empty_sentence_saved_not_sent(client, fake_stt, query):
    fake_stt.on_finish = [Sentence("", 0, 100, None), Sentence("네", 200, 300, "1")]
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        ws.send_json({"type": "stop"})
        assert ws.receive_json()["text"] == "네"
        expect_close(ws, 1000)
    assert query("select text from aom.transcripts where session_id = %s order by id", sid) == [("",), ("네",)]


def test_last_sentence_before_close(client, fake_stt):
    fake_stt.on_finish = [Sentence("마지막 말", 0, 900, "1")]
    with client.websocket_connect(URL) as ws:
        open_session(ws)
        ws.send_json({"type": "stop"})
        assert ws.receive_json()["text"] == "마지막 말"
        expect_close(ws, 1000)


def test_stt_open_fails_internal(client, query, monkeypatch):
    async def broken(user_name=None):
        raise SttError("키 없음")

    monkeypatch.setattr(stt, "open_stt", broken)
    msg = start_msg()
    with client.websocket_connect(URL) as ws:
        ws.send_json(msg)
        expect_close(ws, 1011, "internal")
    assert session_row(query, msg["session_id"])[1] == "error"


def test_stt_failure_midstream_internal(client, fake_stt, query):
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        fake_stt.fail = True
        ws.send_bytes(bytes(FRAME))
        expect_close(ws, 1011, "internal")
    assert session_row(query, sid)[1] == "error"


def test_short_sentence_saved_not_detected(client, fake_stt, fake_ask, query):
    fake_stt.on_finish = [Sentence("네.", 0, 300, "1")]
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        ws.send_json({"type": "stop"})
        assert ws.receive_json()["text"] == "네."
        expect_close(ws, 1000)
    assert query("select text from aom.transcripts where session_id = %s", sid) == [("네.",)]
    assert fake_ask.inputs == []


def test_state_sent(client, fake_stt, fake_ask):
    fake_stt.on_finish = [Sentence("강의 시작하겠습니다", 0, 900, "1")]
    fake_ask.replies = [no_change(kind="state", what="강의를 듣는 중", evidence=[1])]
    with client.websocket_connect(URL) as ws:
        open_session(ws)
        ws.send_json({"type": "stop"})
        assert ws.receive_json()["type"] == "transcript"
        assert ws.receive_json() == {"type": "state", "at": "2026-11-28T12:40:00.900+09:00", "summary": "강의를 듣는 중"}
        expect_close(ws, 1000)


def test_user_name_in_input(client, fake_stt, fake_ask):
    fake_stt.on_finish = [Sentence("내일 회의 있어요", 0, 900, "1")]
    with client.websocket_connect(URL) as ws:
        open_session(ws, user_name="김민수")
        ws.send_json({"type": "stop"})
        ws.receive_json()
        expect_close(ws, 1000)
    assert "김민수" in fake_ask.inputs[0]
    assert fake_stt.user_name == "김민수"  # STT 문맥에도 간다


def test_bad_user_name_is_dropped(client, fake_stt, fake_ask):
    fake_stt.on_finish = [Sentence("내일 회의 있어요", 0, 900, "1")]
    with client.websocket_connect(URL) as ws:
        open_session(ws, user_name="가" * 21)
        ws.send_json({"type": "stop"})
        ws.receive_json()
        expect_close(ws, 1000)
    assert fake_stt.user_name is None and "유저 이름: 모름" in fake_ask.inputs[0]


def test_location_move_detects(client, fake_stt, fake_ask):
    fake_stt.emit = [(FRAME, Sentence("이제 출발하자", 0, 900, "1"))]
    fake_ask.replies = [no_change(kind="state", what="출발 준비", evidence=[1])]
    loc = {"type": "location", "at": "2026-11-28T12:40:00.000+09:00", "lat": 37.5665, "lng": 126.978}
    with client.websocket_connect(URL) as ws:
        open_session(ws)
        ws.send_json(loc)  # 첫 위치는 기준점
        ws.send_bytes(bytes(FRAME))
        assert ws.receive_json()["type"] == "transcript"
        assert ws.receive_json()["type"] == "state"  # 1회차가 끝났다
        ws.send_json(loc | {"at": "2026-11-28T12:41:00.000+09:00", "lat": 37.5685})  # 약 220m
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)
    assert len(fake_ask.inputs) == 2
    assert "37.5685" in fake_ask.inputs[1]


def test_stream_saves_event(client, fake_stt, fake_ask, query):
    fake_stt.emit = [(FRAME, Sentence("다음 주 목요일은 휴강입니다", 0, 90, "1"))]
    fake_ask.replies = [no_change(call=True, kind="event", category="person", what="교수 소개", evidence=[1])]
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        ws.send_bytes(bytes(FRAME))
        assert ws.receive_json()["type"] == "transcript"
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)
    [(eid, called, reason, prompt, who, stage, models)] = query(
        "select event_id, called, reason, prompt, context->>'who', stage_ms, models from aom.events"
        " where session_id = %s", sid)
    assert eid.startswith("e_")
    assert (called, reason, prompt) == (False, "MVP 기준 밖", "")  # ⑥-a 뒤 값. 채우기가 까닭을 덮지 않는다
    assert who == "채운 사람"  # 부르지 않은 사건도 나머지 칸을 채운다
    assert set(stage) == {"stt", "detect", "gate", "save", "fill"} and isinstance(stage["stt"], int)
    assert models == {"stt": STT_NAME, "detect": detect.MODEL}


def test_stream_event_save_fails_state_still_sent(client, fake_stt, fake_ask, monkeypatch):
    async def broken(*a):
        raise RuntimeError("DB 끊김")

    monkeypatch.setattr(routes.db, "insert_event", broken)
    fake_stt.on_finish = [Sentence("강의 시작하겠습니다", 0, 900, "1")]
    fake_ask.replies = [no_change(kind="state", what="강의를 듣는 중", evidence=[1])]
    with client.websocket_connect(URL) as ws:
        open_session(ws)
        ws.send_json({"type": "stop"})
        assert ws.receive_json()["type"] == "transcript"
        assert ws.receive_json()["type"] == "state"
        expect_close(ws, 1000)


def test_stream_loads_prev_state(client, fake_stt, fake_ask):
    """직전 상태는 세션이 바뀌어도 이어진다 (A-8 2.5)."""
    fake_stt.on_finish = [Sentence("강의 시작하겠습니다", 0, 900, "1")]
    fake_ask.replies = [no_change(kind="state", what="강의를 듣는 중", evidence=[1])]
    with client.websocket_connect(URL) as ws:
        open_session(ws)
        ws.send_json({"type": "stop"})
        ws.receive_json(), ws.receive_json()
        expect_close(ws, 1000)
    fake_stt.__init__()  # 큐가 앞 세션의 이벤트 루프에 묶여 있다
    fake_stt.on_finish = [Sentence("질문 있습니다", 0, 900, "2")]
    with client.websocket_connect(URL) as ws:
        open_session(ws, started_at="2026-11-28T13:00:00.000+09:00")
        ws.send_json({"type": "stop"})
        ws.receive_json()
        expect_close(ws, 1000)
    assert "직전 상태: 강의를 듣는 중 (11-28 12:40)" in fake_ask.inputs[1]


CALL = dict(call=True, kind="event", category="schedule", what="12월 3일(목) 휴강", evidence=[1])


def test_stream_sends_trigger(client, fake_stt, fake_ask, query, harness):
    fake_stt.emit = [(FRAME, Sentence("다음 주 목요일은 휴강입니다", 0, 90, "1"))]
    fake_ask.replies = [no_change(**CALL)]
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        ws.send_json({"type": "location", "at": "2026-11-28T12:40:00.000+09:00", "lat": 37.5665, "lng": 126.978})
        ws.send_bytes(bytes(FRAME))
        assert ws.receive_json()["type"] == "transcript"
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)
    [(eid, status, tid, stage, who, state)] = query(
        "select event_id, trigger_status, trigger_id, stage_ms, context->>'who', current_state from aom.events"
        " where session_id = %s", sid)
    assert (status, tid) == ("sent", "t_1")  # 닫기 전에 남은 트리거를 기다렸다
    assert set(stage) == {"stt", "detect", "gate", "save", "trigger", "fill"}
    assert (who, state) == ("채운 사람", "채운 상태")  # 트리거와 같이 돌려 채운 칸
    [req] = harness.requests
    sent = json.loads(req.content)
    assert req.headers["X-User-Id"] == "u_1" and sent["event_id"] == eid
    assert sent["when"] == {"start": "2026-11-28T12:40:00.000+09:00", "end": "2026-11-28T12:40:00.090+09:00"}
    assert sent["location"]["lat"] == 37.5665


def test_stream_trigger_off_the_line(client, fake_stt, fake_ask, harness):
    """트리거가 느려도 처리 줄은 다음 회차로 간다 (A-8 4절)."""
    order = []
    handle, ask = harness.handle, fake_ask.__call__

    async def slow_harness(request):
        harness.delay = 0.3
        r = await handle(request)
        order.append("trigger")
        return r

    async def logged_ask(user_input):
        order.append("ask")
        return await ask(user_input)

    harness.handle = slow_harness
    routes.detect.ask = logged_ask  # fake_ask fixture의 monkeypatch가 끝에 되돌린다
    fake_stt.emit = [(FRAME, Sentence("다음 주 목요일은 휴강입니다", 0, 90, "1")),
                     (FRAME * 2, Sentence("강의 계속하겠습니다", 100, 190, "1"))]
    fake_ask.replies = [no_change(**CALL)]
    with client.websocket_connect(URL) as ws:
        open_session(ws)
        ws.send_bytes(bytes(FRAME))
        assert ws.receive_json()["type"] == "transcript"
        ws.send_bytes(bytes(FRAME))
        assert ws.receive_json()["type"] == "transcript"
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)
    assert order == ["ask", "ask", "trigger"]


def test_detect_starts_before_transcript_saved(client, fake_stt, monkeypatch):
    """저장을 기다리지 않고 변화 감지를 먼저 건다. 저장 시간만큼 선톡이 빨라진다."""
    order = []
    insert = routes.db.insert_transcript

    async def slow_insert(*a):
        await asyncio.sleep(0.05)
        await insert(*a)
        order.append("saved")

    async def ask(user_input):
        order.append("asked")
        return no_change()

    monkeypatch.setattr(routes.db, "insert_transcript", slow_insert)
    monkeypatch.setattr(detect, "ask", ask)
    fake_stt.emit = [(FRAME, Sentence("내일 세 시에 회의 있어요", 0, 100, "1"))]
    with client.websocket_connect(URL) as ws:
        ws.send_json(start_msg())
        ws.receive_json()
        ws.send_bytes(silent_wav_pcm(0.1))
        assert ws.receive_json()["type"] == "transcript"
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)  # 저장이 끝난 뒤에 닫힌다
    assert order == ["asked", "saved"]


def test_partial_sent_when_requested(client, fake_stt):
    """start에 partial: true를 넣은 앱에만 미확정 전사를 보낸다."""
    fake_stt.emit = [(FRAME, stt.Partial("내일 세")), (FRAME, Sentence("내일 세 시에 회의 있어요", 0, 100, "1"))]
    with client.websocket_connect(URL) as ws:
        open_session(ws, partial=True)
        ws.send_bytes(silent_wav_pcm(0.1))
        assert ws.receive_json() == {"type": "partial", "text": "내일 세"}
        assert ws.receive_json()["type"] == "transcript"
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)


def test_partial_off_by_default(client, fake_stt, query):
    fake_stt.emit = [(FRAME, stt.Partial("내일 세")), (FRAME, Sentence("내일 세 시에 회의 있어요", 0, 100, "1"))]
    with client.websocket_connect(URL) as ws:
        sid = open_session(ws)
        ws.send_bytes(silent_wav_pcm(0.1))
        assert ws.receive_json()["type"] == "transcript"
        ws.send_json({"type": "stop"})
        expect_close(ws, 1000)
    assert query("select count(*) from aom.transcripts where session_id = %s", sid) == [(1,)]  # 저장하지 않는다
