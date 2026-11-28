from datetime import datetime, timedelta

BYTES_PER_SECOND = 32000  # 16kHz × 2바이트 × 1채널


def device_time(started_at: datetime, nbytes: int) -> datetime:
    """세션 시작부터 nbytes 바이트 뒤 샘플의 기기 시계 시각."""
    return started_at + timedelta(microseconds=nbytes * 1_000_000 // BYTES_PER_SECOND)
