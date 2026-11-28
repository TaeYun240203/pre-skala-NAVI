import asyncio

import pytest

from aom import db, stt
from aom.stt import Sentence, SentenceAssembler


def tok(text, start, end, speaker="1", final=True):
    return {"text": text, "start_ms": start, "end_ms": end, "speaker": speaker, "is_final": final}


def test_final_only():
    a = SentenceAssembler()
    assert a.feed([tok("안녕", 0, 300), tok("하세요", 300, 600, final=False)]) == []
    assert a.flush() == [Sentence("안녕", 0, 300, "1")]


def test_split_on_markers():
    a = SentenceAssembler()
    out = a.feed([tok("내일", 100, 400), tok(" 봐요", 400, 800), {"text": "<end>", "is_final": True}])
    assert out == [Sentence("내일 봐요", 100, 800, "1")]
    out = a.feed([tok("네", 1000, 1200), {"text": "<fin>", "is_final": True}])
    assert out == [Sentence("네", 1000, 1200, "1")]


def test_split_on_speaker_change():
    a = SentenceAssembler()
    out = a.feed([tok("언제", 0, 300, "1"), tok("목요일", 400, 900, "2")])
    assert out == [Sentence("언제", 0, 300, "1")]
    assert a.flush() == [Sentence("목요일", 400, 900, "2")]


def test_flush_rest():
    a = SentenceAssembler()
    a.feed([tok(" 끝", 0, 200)])
    assert a.flush() == [Sentence("끝", 0, 200, "1")]
    assert a.flush() == []


def test_markers_only_no_sentence():
    a = SentenceAssembler()
    assert a.feed([{"text": "<end>", "is_final": True}, {"text": "<fin>", "is_final": True}]) == []


def test_config():
    c = stt.soniox_config()
    assert c["model"] == "stt-rt-v6"
    assert (c["audio_format"], c["sample_rate"], c["num_channels"]) == ("pcm_s16le", 16000, 1)
    assert c["enable_speaker_diarization"] is True
    assert c["enable_endpoint_detection"] is False  # VAD 뒤 finalize (A-8 2.3)
    assert "api_key" not in c


def test_api_key_env_first(db_url, monkeypatch):
    asyncio.run(db.set_config("SONIOX_API_KEY", "from-db"))
    monkeypatch.setenv("SONIOX_API_KEY", "from-env")
    assert asyncio.run(stt.api_key()) == "from-env"


def test_api_key_from_db(db_url, monkeypatch):
    monkeypatch.delenv("SONIOX_API_KEY", raising=False)
    asyncio.run(db.set_config("SONIOX_API_KEY", "from-db"))
    assert asyncio.run(stt.api_key()) == "from-db"


def test_api_key_missing(db_url, monkeypatch):
    monkeypatch.delenv("SONIOX_API_KEY", raising=False)
    with pytest.raises(stt.SttError):
        asyncio.run(stt.api_key())
