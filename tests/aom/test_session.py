from datetime import datetime, timedelta

from aom.session import device_time

T0 = datetime.fromisoformat("2026-11-28T12:40:00.000+09:00")


def test_device_time():
    assert device_time(T0, 32000) == T0 + timedelta(seconds=1)
    assert device_time(T0, 80000) == T0 + timedelta(seconds=2.5)
    assert device_time(T0, 3200) == T0 + timedelta(seconds=0.1)
    assert device_time(T0, 0) == T0
