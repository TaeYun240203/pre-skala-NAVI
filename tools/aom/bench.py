"""지연 집계: 서버 로그의 회차 줄과 가짜 앱 출력의 lag 줄에서 p50·p95를 낸다.

docker logs aom-app 2>&1 | python tools/aom/bench.py      # detect_ms, e2e_ms (발화 끝 → 판단 끝), pre_ms (발화 끝 → 회차 시작)
python tools/aom/fake_app.py a.wav | python tools/aom/bench.py   # lag (발화 끝 → 앱이 문장을 받음)
"""
import re
import statistics
import sys

PATTERNS = {"detect_ms": r"detect_ms=(\d+)", "e2e_ms": r"e2e_ms=(\d+)", "lag_s": r"lag (-?[\d.]+)s"}


def summary(text: str) -> dict:
    out = {}
    series = {name: [float(x) for x in re.findall(pattern, text)] for name, pattern in PATTERNS.items()}
    series["pre_ms"] = [float(e) - float(d) for d, e in re.findall(r"detect_ms=(\d+) e2e_ms=(\d+)", text)]
    for name, v in series.items():
        v.sort()
        if v:
            cuts = statistics.quantiles(v, n=20, method="inclusive") if len(v) > 1 else v * 19
            out[name] = {"n": len(v), "p50": statistics.median(v), "p95": cuts[18], "max": v[-1]}
    return out


if __name__ == "__main__":
    for name, s in summary(sys.stdin.read()).items():
        print(f"{name}: n={s['n']} p50={s['p50']:.2f} p95={s['p95']:.2f} max={s['max']:.2f}")
