import io
import time
import uuid
import wave
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aom import routes
from main import app

URL = "/aom/v1/stream"
FRAME = 3200  # 0.1초


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("AOM_WS_TOKEN", "test-token")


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
        expect_close(ws, 1008, "bad_start")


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
