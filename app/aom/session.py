from datetime import datetime, timedelta

BYTES_PER_SECOND = 32000  # 16kHz × 2바이트 × 1채널


def device_time(started_at: datetime, nbytes: int) -> datetime:
    """세션 시작부터 nbytes 바이트 뒤 샘플의 기기 시계 시각."""
    return started_at + timedelta(microseconds=nbytes * 1_000_000 // BYTES_PER_SECOND)


def received_at(frames, byte: int) -> float | None:
    """frames = (누적 바이트, 받은 서버 시각) 순서열. byte번째 바이트가 든 프레임을 받은 시각 (A-8 5.2 t0)."""
    hit = None
    for total, t in reversed(frames):  # 찾는 문장은 거의 끝쪽이다
        if total < byte:
            break
        hit = t
    return hit
