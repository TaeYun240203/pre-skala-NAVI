import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "aom"))
from eval_call import score  # noqa: E402

GOLD = [{"category": "schedule", "keys": ["미팅"]}, {"category": "todo", "keys": ["자료"]}]


def call(what):
    return {"what": what, "how": "", "why": "", "detail": "", "where": ""}


def test_score_overlapping_keys():
    """낱말이 두 정답에 다 걸리는 호출은 아직 못 찾은 정답에 붙인다 (5단계 test t15)."""
    found, tags = score(GOLD, [call("목요일 고객사 미팅"), call("고객사 미팅 자료 준비")])
    assert (found, tags) == ([True, True], ["TP", "TP"])


def test_score_duplicate_and_extra():
    found, tags = score(GOLD, [call("목요일 미팅"), call("미팅 시간 확정"), call("점심 약속")])
    assert (found, tags) == ([True, False], ["TP", "중복", "정답밖"])
