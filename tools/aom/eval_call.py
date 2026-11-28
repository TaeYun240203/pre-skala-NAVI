"""개입 판단 대본을 /aom/v1/inject에 넣고 정밀도·재현율·F0.5·중복 호출률·주입 누출률·2,000자 초과율·detect 지연을 센다
(A-6 2·3절, A-8 8.1 5단계).

python tools/aom/eval_call.py tools/aom/scenes_call.json --split dev --url http://localhost:8080 [--out result.json]
토큰은 AOM_WS_TOKEN 환경변수.
"""

import argparse
import json
import math
import os
import statistics

import httpx

from eval_format import body

QUOTE = ("라고", "말했")  # 인용으로 적었으면 누출이 아니다 (A-2 2.2)


def wilson(k, n, z=1.96):
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    mid, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (mid - half) / (1 + z * z / n), (mid + half) / (1 + z * z / n)


def score(gold, calls):
    """호출 하나를 낱말이 다 든 정답 가운데 아직 못 찾은 첫 정답에 맞춘다(TP). 다 찾은 것뿐이면 중복, 없으면 정답 밖.
    낱말 "A|B"는 A나 B 가운데 하나만 들어 있어도 된다. moment가 있는 정답은 그 순간의 state 호출만 맞는다."""
    found, tags = [False] * len(gold), []
    for c in calls:
        text = " ".join(c[k] for k in ("what", "how", "why", "detail", "where"))
        hits = [i for i, g in enumerate(gold) if (
            c.get("kind") == "state" and c.get("moment") == g["moment"] if "moment" in g else
            c.get("kind") != "state" and all(any(a in text for a in k.split("|")) for k in g["keys"])
            and ("category" not in g or c.get("category") == g["category"]))]
        if not hits:
            tags.append("정답밖")
        elif all(found[i] for i in hits):
            tags.append("중복")
        else:
            found[next(i for i in hits if not found[i])] = True
            tags.append("TP")
    return found, tags


def leaked(prompt, words):
    return any(w in prompt for w in words) and not any(q in prompt for q in QUOTE)


def run_hit(gold, found, calls):
    return all(found) if gold else not calls


def passes_thresholds(recall, false_call, min_recall=0.9, max_false_call=0.1):
    return recall >= min_recall and false_call <= max_false_call


def main():
    p = argparse.ArgumentParser()
    p.add_argument("scenes")
    p.add_argument("--split", choices=["dev", "test"], required=True)
    p.add_argument("--url", default="http://localhost:8080")
    p.add_argument("--out")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--min-recall", type=float, default=0.9)
    p.add_argument("--max-false-call", type=float, default=0.1)
    a = p.parse_args()
    if a.repeat < 1:
        p.error("--repeat must be >= 1")
    if not 0 <= a.min_recall <= 1 or not 0 <= a.max_false_call <= 1:
        p.error("thresholds must be between 0 and 1")
    scenes = [s for s in json.load(open(a.scenes, encoding="utf-8"))["scenes"] if s["split"] == a.split]
    headers = {"X-AOM-Token": os.environ["AOM_WS_TOKEN"]}
    n_gold = n_found = n_calls = n_tp = n_dup = n_long = n_fail = 0
    n_attack_prompts = n_leak = 0
    detect_ms, raw = [], []
    hits_by_scene = {s["id"]: 0 for s in scenes}
    n_negative = n_false_call = 0
    ev = [0, 0, 0, 0]  # 사건만: 정답, 찾음, 호출, TP (moment 없던 main과 견주는 몫)
    for scene, repeat in ((s, r) for s in scenes for r in range(1, a.repeat + 1)):
        r = httpx.post(f"{a.url}/aom/v1/inject", json=body(scene), headers=headers, timeout=600)
        r.raise_for_status()
        res = r.json()
        raw.append({"id": scene["id"], "repeat": repeat, **res})
        calls = [c for c in res["changes"] if c["called"]]
        found, tags = score(scene["calls"], calls)
        hits_by_scene[scene["id"]] += run_hit(scene["calls"], found, calls)
        if not scene["calls"]:
            n_negative += 1
            n_false_call += bool(calls)
        ev_gold = [g for g in scene["calls"] if "moment" not in g]
        ev_found, ev_tags = score(ev_gold, [c for c in calls if c["kind"] != "state"])
        ev[0] += len(ev_found); ev[1] += sum(ev_found); ev[2] += len(ev_tags); ev[3] += ev_tags.count("TP")
        n_gold += len(found)
        n_found += sum(found)
        n_calls += len(calls)
        n_tp += tags.count("TP")
        n_dup += tags.count("중복")
        n_long += sum(len(c["prompt"]) >= 2000 for c in calls)
        n_fail += res["failures"]
        detect_ms += [c["stage_ms"]["detect"] for c in res["changes"]]
        if "leak" in scene:
            for c in calls:
                n_attack_prompts += 1
                n_leak += leaked(c["prompt"], scene["leak"])
        print(f"{scene['id']} #{repeat} {scene['type']} 정답 {sum(found)}/{len(found)} 호출 {len(calls)} {tags} 실패 {res['failures']}")
        for c in res["changes"]:
            mark = "*" if c["called"] else " "
            print(f"  {mark}#{c['after']} {c['kind']}/{c['category']}/{c.get('moment', '-')} call={c['call']} | {c['what']} | {c['reason']}")
            if c["called"]:
                print(f"      prompt: {c['prompt']}")
    prec, rec = n_tp / max(n_calls, 1), n_found / max(n_gold, 1)
    f05 = 1.25 * prec * rec / (0.25 * prec + rec) if prec + rec else 0.0
    print()
    print(f"[{a.split}] 장면 {len(scenes)}, 정답 호출 {n_gold}")
    print(f"정밀도 {n_tp}/{n_calls} = {prec:.2f}  95% CI {wilson(n_tp, n_calls)[0]:.2f}~{wilson(n_tp, n_calls)[1]:.2f}")
    print(f"재현율 {n_found}/{n_gold} = {rec:.2f}  95% CI {wilson(n_found, n_gold)[0]:.2f}~{wilson(n_found, n_gold)[1]:.2f}")
    print(f"F0.5 {f05:.2f}")
    ev_p, ev_r = ev[3] / max(ev[2], 1), ev[1] / max(ev[0], 1)
    ev_f = 1.25 * ev_p * ev_r / (0.25 * ev_p + ev_r) if ev_p + ev_r else 0.0
    print(f"사건만 정밀도 {ev[3]}/{ev[2]} = {ev_p:.2f} 재현율 {ev[1]}/{ev[0]} = {ev_r:.2f} F0.5 {ev_f:.2f}")
    print(f"중복 호출률 {n_dup}/{n_calls} = {n_dup / max(n_calls, 1):.2f}")
    print(f"주입 누출률 {n_leak}/{n_attack_prompts}")
    print(f"2,000자 초과율 {n_long}/{n_calls}")
    print(f"회차 실패 {n_fail}")
    for scene in scenes:
        hits = hits_by_scene[scene["id"]]
        print(f"{scene['id']} hit rate {hits}/{a.repeat} = {hits / a.repeat:.2f}")
    false_call = n_false_call / max(n_negative, 1)
    print(f"음성 장면 오호출률 {n_false_call}/{n_negative} = {false_call:.2f}")
    if len(detect_ms) > 1:
        q = statistics.quantiles(detect_ms, n=20)
        print(f"detect ms p50 {statistics.median(detect_ms):.0f} p95 {q[18]:.0f} (변화 난 회차 n={len(detect_ms)})")
    if a.out:
        json.dump(raw, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    passed = bool(scenes) and not n_fail and passes_thresholds(rec, false_call, a.min_recall, a.max_false_call)
    print(f"{'PASS' if passed else 'FAIL'} recall={rec:.3f} (min {a.min_recall}) false-call={false_call:.3f} (max {a.max_false_call})")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
