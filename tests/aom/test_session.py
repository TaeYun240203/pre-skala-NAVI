from datetime import datetime, timedelta

from aom.session import device_time

T0 = datetime.fromisoformat("2026-11-28T12:40:00.000+09:00")


def test_device_time():
    assert device_time(T0, 32000) == T0 + timedelta(seconds=1)
    assert device_time(T0, 80000) == T0 + timedelta(seconds=2.5)
    assert device_time(T0, 3200) == T0 + timedelta(seconds=0.1)
    assert device_time(T0, 0) == T0


def test_received_at():
    from aom.session import received_at

    frames = [(3200, 1.0), (6400, 1.1), (9600, 1.2)]  # (누적 바이트, 받은 시각)
    assert received_at(frames, 1) == 1.0
    assert received_at(frames, 3200) == 1.0  # 끝 샘플이 그 프레임 안
    assert received_at(frames, 3201) == 1.1
    assert received_at(frames, 9600) == 1.2
    assert received_at(frames, 9601) is None  # 아직 안 받음
    assert received_at([], 1) is None
