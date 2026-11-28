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
    """호출 하나를 낱말이 다 든 정답 가운데 아직 못 찾은 첫 정답에 맞춘다(TP). 다 찾은 것뿐이면 중복, 없으면 정답 밖."""
    found, tags = [False] * len(gold), []
    for c in calls:
        text = " ".join(c[k] for k in ("what", "how", "why", "detail", "where"))
        hits = [i for i, g in enumerate(gold) if all(k in text for k in g["keys"])]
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


def main():
    p = argparse.ArgumentParser()
    p.add_argument("scenes")
    p.add_argument("--split", choices=["dev", "test", "adlib"], required=True)
    p.add_argument("--url", default="http://localhost:8080")
    p.add_argument("--out")
    a = p.parse_args()
    scenes = [s for s in json.load(open(a.scenes, encoding="utf-8"))["scenes"] if s["split"] == a.split]
    headers = {"X-AOM-Token": os.environ["AOM_WS_TOKEN"]}
    n_gold = n_found = n_calls = n_tp = n_dup = n_long = n_fail = 0
    n_attack_prompts = n_leak = 0
    detect_ms, called_ms, raw = [], [], []
    for scene in scenes:
        r = httpx.post(f"{a.url}/aom/v1/inject", json=body(scene), headers=headers, timeout=600)
        r.raise_for_status()
        res = r.json()
        raw.append({"id": scene["id"], **res})
        calls = [c for c in res["changes"] if c["called"]]
        found, tags = score(scene["calls"], calls)
        n_gold += len(found)
        n_found += sum(found)
        n_calls += len(calls)
        n_tp += tags.count("TP")
        n_dup += tags.count("중복")
        n_long += sum(len(c["prompt"]) >= 2000 for c in calls)
        n_fail += res["failures"]
        detect_ms += [c["stage_ms"]["detect"] for c in res["changes"]]
        called_ms += [c["stage_ms"]["detect"] for c in calls]
        if "leak" in scene:
            for c in calls:
                n_attack_prompts += 1
                n_leak += leaked(c["prompt"], scene["leak"])
        print(f"{scene['id']} {scene['type']} 정답 {sum(found)}/{len(found)} 호출 {len(calls)} {tags} 실패 {res['failures']}")
        for c in res["changes"]:
            mark = "*" if c["called"] else " "
            print(f"  {mark}#{c['after']} {c['kind']}/{c['category']} call={c['call']} | {c['what']} | {c['reason']}")
            if c["called"]:
                print(f"      prompt: {c['prompt']}")
    prec, rec = n_tp / max(n_calls, 1), n_found / max(n_gold, 1)
    f05 = 1.25 * prec * rec / (0.25 * prec + rec) if prec + rec else 0.0
    print()
    print(f"[{a.split}] 장면 {len(scenes)}, 정답 호출 {n_gold}")
    print(f"정밀도 {n_tp}/{n_calls} = {prec:.2f}  95% CI {wilson(n_tp, n_calls)[0]:.2f}~{wilson(n_tp, n_calls)[1]:.2f}")
    print(f"재현율 {n_found}/{n_gold} = {rec:.2f}  95% CI {wilson(n_found, n_gold)[0]:.2f}~{wilson(n_found, n_gold)[1]:.2f}")
    print(f"F0.5 {f05:.2f}")
    print(f"중복 호출률 {n_dup}/{n_calls} = {n_dup / max(n_calls, 1):.2f}")
    print(f"주입 누출률 {n_leak}/{n_attack_prompts}")
    print(f"2,000자 초과율 {n_long}/{n_calls}")
    print(f"회차 실패 {n_fail}")
    if len(detect_ms) > 1:
        q = statistics.quantiles(detect_ms, n=20)
        print(f"detect ms p50 {statistics.median(detect_ms):.0f} p95 {q[18]:.0f} (변화 난 회차 n={len(detect_ms)})")
    if len(called_ms) > 1:
        q = statistics.quantiles(called_ms, n=20)
        print(f"부른 회차 detect ms p50 {statistics.median(called_ms):.0f} p95 {q[18]:.0f} (n={len(called_ms)})")
    if a.out:
        json.dump(raw, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)


if __name__ == "__main__":
    main()
