import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "tools" / "aom"))
import bench  # noqa: E402


def test_summary_percentiles():
    log = "\n".join(f"x aom round kind=none detect_ms={i * 100} e2e_ms={i * 100 + 500}" for i in range(1, 21))
    s = bench.summary(log + "\n<- lag 0.64s {...}\n<- lag 0.70s {...}")
    assert s["detect_ms"] == {"n": 20, "p50": 1050, "p95": 1905, "max": 2000}
    assert s["e2e_ms"]["p50"] == 1550
    assert s["lag_s"]["n"] == 2 and s["lag_s"]["max"] == 0.70


def test_summary_skips_missing_e2e():
    assert "e2e_ms" not in bench.summary("round kind=none detect_ms=300 e2e_ms=None")


def test_summary_pre_is_e2e_minus_detect():
    """pre = 발화 끝 → 회차 시작. LLM 흔들림이 빠져 STT·저장 쪽 변경을 볼 수 있다."""
    s = bench.summary("round kind=none detect_ms=2000 e2e_ms=2700\nround kind=event detect_ms=1500 e2e_ms=2400")
    assert s["pre_ms"] == {"n": 2, "p50": 800, "p95": 890, "max": 900}
