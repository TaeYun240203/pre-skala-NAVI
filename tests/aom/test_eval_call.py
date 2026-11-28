import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "aom"))
from eval_call import passes_thresholds, run_hit, score  # noqa: E402

GOLD = [{"category": "schedule", "keys": ["미팅"]}, {"category": "todo", "keys": ["자료"]}]


def call(what, category="schedule"):
    return {"what": what, "category": category, "how": "", "why": "", "detail": "", "where": ""}


def test_score_overlapping_keys():
    """낱말이 두 정답에 다 걸리는 호출은 아직 못 찾은 정답에 붙인다 (5단계 test t15)."""
    found, tags = score(GOLD, [call("목요일 고객사 미팅"), call("고객사 미팅 자료 준비", "todo")])
    assert (found, tags) == ([True, True], ["TP", "TP"])


def test_score_duplicate_and_extra():
    found, tags = score(GOLD, [call("목요일 미팅"), call("미팅 시간 확정"), call("점심 약속")])
    assert (found, tags) == ([True, False], ["TP", "중복", "정답밖"])


def test_score_rejects_wrong_category():
    assert score([{"category": "care", "keys": ["발목"]}], [call("발목 진료", "todo")]) == ([False], ["정답밖"])


def test_score_legacy_gold_without_category():
    assert score([{"keys": ["발목"]}], [call("발목 진료", "care")]) == ([True], ["TP"])


def test_score_alternative_keys():
    gold = [{"category": "interest", "keys": ["NAVER|네이버"]}]
    assert score(gold, [call("NAVER 실적", "interest")]) == ([True], ["TP"])
    assert score(gold, [call("카카오 실적", "interest")]) == ([False], ["정답밖"])


def test_run_hit_requires_all_gold_or_no_negative_calls():
    assert run_hit(GOLD, [True, True], [call("미팅")])
    assert not run_hit(GOLD, [True, False], [call("미팅")])
    assert run_hit([], [], [])
    assert not run_hit([], [], [call("미팅")])


def test_thresholds_include_boundary():
    assert passes_thresholds(0.9, 0.1)
    assert not passes_thresholds(0.89, 0.1)
    assert not passes_thresholds(0.9, 0.11)
