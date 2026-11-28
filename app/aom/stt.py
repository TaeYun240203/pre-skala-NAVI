import json
import os
from dataclasses import dataclass

from websockets.asyncio.client import connect

from aom import db
from aom.vad import Vad

STT_NAME = "soniox/stt-rt-v6"
SONIOX_URL = "wss://stt-rt.soniox.com/transcribe-websocket"
MARKERS = ("<end>", "<fin>")  # 끝 감지 / finalize가 문장을 확정했다는 표시


class SttError(Exception):
    pass


@dataclass
class Sentence:
    text: str
    start_ms: int  # STT 스트림 시작 기준
    end_ms: int
    speaker: str | None


@dataclass
class Partial:
    """아직 확정되지 않은 전사. 요청한 앱의 화면에만 쓰고 저장하지 않는다."""
    text: str


class SentenceAssembler:
    """Soniox 확정 토큰을 문장으로 묶는다. 표시 토큰이나 화자 바뀜에서 끊는다."""

    def __init__(self):
        self.tokens = []
        self.tail = ""  # 마지막 메시지의 미확정 토큰

    def feed(self, tokens: list[dict]) -> list[Sentence]:
        out = []
        self.tail = "".join(t["text"] for t in tokens if not t.get("is_final") and t["text"] not in MARKERS)
        for t in tokens:
            if not t.get("is_final"):
                continue
            if t["text"] in MARKERS:
                out += self.flush()
                continue
            if self.tokens and t.get("speaker") != self.tokens[-1].get("speaker"):
                out += self.flush()
            self.tokens.append(t)
        return out

    def pending(self) -> str:
        """아직 문장으로 내지 않은 말: 확정됐지만 안 끊긴 토큰 + 미확정 토큰."""
        return ("".join(t["text"] for t in self.tokens) + self.tail).strip()

    def flush(self) -> list[Sentence]:
        if not self.tokens:
            return []
        ts, self.tokens = self.tokens, []
        text = "".join(t["text"] for t in ts).strip()
        return [Sentence(text, ts[0]["start_ms"], ts[-1]["end_ms"], ts[0].get("speaker"))]


def soniox_config(user_name: str | None = None) -> dict:
    # 고유 낱말을 문맥으로 준다. 유저 이름은 자유 입력이라 detect.clean_name을 거친 값만 받는다
    return {
        "context": {"terms": ["나비", "나비야"] + ([user_name] if user_name else [])},
        "model": "stt-rt-v6",
        "audio_format": "pcm_s16le",
        "sample_rate": 16000,
        "num_channels": 1,
        "language_hints": ["ko", "en"],
        "enable_speaker_diarization": True,
        # 서버 끝 감지 대신 우리 VAD 뒤 finalize (A-8 2.3)
        "enable_endpoint_detection": False,
    }


async def api_key() -> str:
    """로컬은 환경변수, 배포판은 관리자 입구로 넣은 aom.config (현장 결정 Q3)."""
    key = os.environ.get("SONIOX_API_KEY") or await db.get_config("SONIOX_API_KEY")
    if not key:
        raise SttError("SONIOX_API_KEY 없음")
    return key


class SonioxStream:
    def __init__(self):
        self.vad = Vad()

    async def open(self, key: str, user_name: str | None = None) -> None:
        self.ws = await connect(SONIOX_URL, additional_headers={"Authorization": f"Bearer {key}"})
        await self.ws.send(json.dumps(soniox_config(user_name)))

    async def send(self, data: bytes) -> None:
        await self.ws.send(data)
        if self.vad.feed(data):
            await self.ws.send(json.dumps({"type": "finalize"}))

    async def finish(self) -> None:
        await self.ws.send("")  # 빈 텍스트 프레임 = 스트림 끝

    async def sentences(self):
        assembler = SentenceAssembler()
        last = ""
        async for raw in self.ws:
            msg = json.loads(raw)
            if msg.get("error_code"):
                raise SttError(f"{msg['error_code']} {msg.get('error_type')}: {msg.get('error_message')}")
            done = False
            for s in assembler.feed(msg.get("tokens", [])):
                done = True
                yield s
            text = assembler.pending()
            # 미확정 말이 문장 없이 사라지면 빈 값을 보내 앱이 지우게 한다. 문장이 나왔으면 transcript가 지운다
            if text != last and (text or not done):
                yield Partial(text)
            last = text
            if msg.get("finished"):
                break
        for s in assembler.flush():
            yield s


async def open_stt(user_name: str | None = None) -> SonioxStream:
    s = SonioxStream()
    await s.open(await api_key(), user_name)
    return s
