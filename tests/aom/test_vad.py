import asyncio
import json

import numpy as np

from aom import stt, vad
from aom.vad import CHUNK, Vad

CHUNK_BYTES = CHUNK * 2


def scripted(probs):
    """청크마다 정해 둔 말소리 확률을 돌려주는 가짜 모델."""
    it = iter(probs)
    return lambda chunk: next(it)


def feed_chunks(v, n):
    return [v.feed(b"\0" * CHUNK_BYTES) for _ in range(n)]


def test_fires_after_silence():
    # 말소리 3청크 뒤 무음 7청크(224ms) → 7번째에서 한 번
    v = Vad(prob=scripted([0.9] * 3 + [0.1] * 7))
    assert feed_chunks(v, 10) == [False] * 9 + [True]


def test_silence_only_never():
    v = Vad(prob=scripted([0.1] * 50))
    assert not any(feed_chunks(v, 50))


def test_short_pause_no_fire():
    # 96ms 쉼은 문장 끝이 아니다
    v = Vad(prob=scripted([0.9] * 3 + [0.1] * 3 + [0.9] * 3))
    assert not any(feed_chunks(v, 9))


def test_fires_once_per_pause():
    v = Vad(prob=scripted([0.9] * 2 + [0.1] * 20 + [0.9] * 2 + [0.1] * 7))
    assert sum(feed_chunks(v, 31)) == 2


def test_odd_frames_buffered():
    # 앱 프레임 크기는 청크와 안 맞는다. 바이트를 모아 청크로 판정한다
    seen = []
    v = Vad(prob=lambda c: seen.append(len(c)) or 0.1)
    v.feed(b"\0" * 1001)
    v.feed(b"\0" * 1047)
    assert seen == [CHUNK, CHUNK]


def test_silero_on_silence():
    v = Vad()
    assert not v.feed(b"\0" * 32000)
    assert 0.0 <= v.prob(np.zeros(CHUNK, np.float32)) < vad.SPEECH_OFF


class FakeWs:
    def __init__(self):
        self.sent = []

    async def send(self, m):
        self.sent.append(m)


def test_send_finalize():
    s = stt.SonioxStream()
    s.ws = FakeWs()
    s.vad = Vad(prob=scripted([0.9] + [0.1] * 7))
    asyncio.run(s.send(b"\0" * CHUNK_BYTES * 8))
    assert s.ws.sent == [b"\0" * CHUNK_BYTES * 8, json.dumps({"type": "finalize"})]
