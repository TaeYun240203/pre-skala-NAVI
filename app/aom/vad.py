"""말소리 감지. 음성은 거르지 않고 Soniox에 finalize를 보낼 때만 정한다 (A-8 2.3)."""
from pathlib import Path

import numpy as np
import onnxruntime as ort

MODEL = Path(__file__).with_name("silero_vad.onnx")  # Silero VAD v5, MIT
CHUNK = 512  # 16kHz에서 32ms. Silero 16kHz 입력 크기
CONTEXT = 64  # Silero는 앞 청크 끝 64샘플을 이어 붙여 받는다
CHUNK_MS = CHUNK * 1000 // 16000
SPEECH_ON, SPEECH_OFF = 0.5, 0.35  # Silero 기본 문턱과 그 아래 0.15
SILENCE_MS = 200  # 현장 녹음으로 다시 본다 (A-8 2.3)

_model = None


def model() -> ort.InferenceSession:
    global _model
    if _model is None:
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1
        _model = ort.InferenceSession(str(MODEL), opts, providers=["CPUExecutionProvider"])
    return _model


class Vad:
    def __init__(self, prob=None):
        self.prob = prob or self.silero
        self.buf = bytearray()
        self.speaking = False
        self.silence_ms = 0
        self.state = np.zeros((2, 1, 128), np.float32)
        self.context = np.zeros((1, CONTEXT), np.float32)

    def silero(self, chunk: np.ndarray) -> float:
        x = np.concatenate([self.context, chunk[None, :]], axis=1)
        out, self.state = model().run(None, {"input": x, "state": self.state, "sr": np.array(16000, np.int64)})
        self.context = x[:, -CONTEXT:]
        return float(out[0][0])

    def feed(self, data: bytes) -> bool:
        """말소리 뒤 무음이 SILENCE_MS 이어지면 True. 다음 말소리 전까지 다시 True는 없다."""
        self.buf += data
        fire = False
        while len(self.buf) >= CHUNK * 2:
            chunk = np.frombuffer(self.buf[: CHUNK * 2], np.int16).astype(np.float32) / 32768
            del self.buf[: CHUNK * 2]
            # ponytail: 이벤트 루프에서 바로 돈다(청크당 1ms 안쪽). 세션이 많아 밀리면 to_thread
            p = self.prob(chunk)
            if p >= SPEECH_ON:
                self.speaking, self.silence_ms = True, 0
            elif self.speaking and p < SPEECH_OFF:
                self.silence_ms += CHUNK_MS
                if self.silence_ms >= SILENCE_MS:
                    self.speaking, fire = False, True
        return fire
