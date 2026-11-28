"""형식화 장면을 /aom/v1/inject에 넣고 사건 재현율·중복률·category 정확도를 센다 (A-6 3.4, A-8 8.1 4단계).

python tools/aom/eval_format.py tools/aom/scenes_format.json --url http://localhost:8080 [--out result.json]
토큰은 AOM_WS_TOKEN 환경변수.
"""

import argparse
import json
import os
import statistics
import uuid
from datetime import datetime, timedelta

import httpx


def body(scene):
    t0 = datetime.fromisoformat(scene["t0"])
    sentences = [
        {"speaker": spk, "text": text, "start": (t0 + timedelta(seconds=sec)).isoformat(),
         # 글자당 0.2초로 말한 길이를 어림한다
         "end": (t0 + timedelta(seconds=sec + max(1, len(text) * 0.2))).isoformat()}
        for sec, spk, text in scene["sentences"]
    ]
    # 직전 상태가 aom.events로 이어지므로 장면마다 새 유저
    out = {"user_id": f"u_eval_{scene['id']}_{uuid.uuid4().hex[:6]}", "user_name": "김민수", "sentences": sentences}
    if "location" in scene:
        out["location"] = scene["location"] | {"at": scene["t0"]}
    return out


def score(gold, changes):
    """예측 사건 하나를 what·detail·where에 정답 낱말이 다 든 첫 정답 사건에 맞춘다."""
    found, dup, extra, cat_ok = [False] * len(gold), 0, 0, 0
    for c in changes:
        if c["kind"] != "event":
            continue
        text = f"{c['what']} {c['detail']} {c['where']}"
        hits = [i for i, g in enumerate(gold) if all(k in text for k in g["keys"])]
        if not hits:
            extra += 1
        elif found[hits[0]]:
            dup += 1
        else:
            found[hits[0]] = True
            cat_ok += c["category"] == gold[hits[0]]["category"]
    return found, dup, extra, cat_ok


def main():
    p = argparse.ArgumentParser()
    p.add_argument("scenes")
    p.add_argument("--url", default="http://localhost:8080")
    p.add_argument("--out")
    a = p.parse_args()
    scenes = json.load(open(a.scenes, encoding="utf-8"))["scenes"]
    headers = {"X-AOM-Token": os.environ["AOM_WS_TOKEN"]}
    n_gold = n_found = n_events = n_dup = n_extra = n_cat = n_fail = 0
    ms, raw = [], []
    for scene in scenes:
        r = httpx.post(f"{a.url}/aom/v1/inject", json=body(scene), headers=headers, timeout=600)
        r.raise_for_status()
        res = r.json()
        raw.append({"id": scene["id"], **res})
        found, dup, extra, cat_ok = score(scene["events"], res["changes"])
        events = [c for c in res["changes"] if c["kind"] == "event"]
        n_gold += len(found)
        n_found += sum(found)
        n_events += len(events)
        n_dup += dup
        n_extra += extra
        n_cat += cat_ok
        n_fail += res["failures"]
        ms += [c["ms"] for c in res["changes"]]
        print(f"{scene['id']} 찾음 {sum(found)}/{len(found)} 사건 {len(events)} 중복 {dup} 정답밖 {extra} 실패 {res['failures']}")
        for c in res["changes"]:
            print(f"   #{c['after']} {c['kind']}/{c['category']} call={c['call']} | {c['what']} | who={c['who']} where={c['where']}")
    print()
    print(f"사건 재현율 {n_found}/{n_gold} = {n_found / n_gold:.2f}")
    print(f"중복률 {n_dup}/{n_events} = {n_dup / max(n_events, 1):.2f}")
    print(f"category 정확도 {n_cat}/{n_found} = {n_cat / max(n_found, 1):.2f}")
    print(f"정답 밖 사건 {n_extra}, 회차 실패 {n_fail}")
    if len(ms) > 1:
        q = statistics.quantiles(ms, n=20)
        print(f"변화 난 회차 ms p50 {statistics.median(ms):.0f} p95 {q[18]:.0f} (n={len(ms)})")
    if a.out:
        json.dump(raw, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
