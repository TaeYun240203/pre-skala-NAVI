"""팀 자원 한도(team-quota) 안에 모든 워크로드가 들어가는지 매니페스트로 검사한다.

실행: uv run -q --with pyyaml python tools/check_quota.py [--root DIR]

`*/deploy/*.yaml` 과 `k8s/*.yaml` 의 Deployment·StatefulSet 컨테이너 requests·limits 를 더하고,
Recreate 가 아닌 Deployment 는 롤링 배포 중 새 Pod 하나가 더 뜨므로 그 Pod 의 값을 한 번 더 더한다.
워크스페이스 매니페스트가 아직 없으면 계획 값을 넣는다. 한도를 넘으면 종료 코드 1.
"""

import argparse
import sys
from pathlib import Path

import yaml

LIMITS_HARD = (4000, 8 * 1024)  # CPU m, Memory Mi
REQUESTS_HARD = (3500, 6 * 1024)
PLANNED_WORKSPACE = {
    "name": "workspace",
    "kind": "Deployment",
    "strategy": "Recreate",
    "requests": (500, 2048),
    "limits": (1400, 4096),
    "source": "planned",
}
MEMORY_UNITS = {"Ki": 1 / 1024, "Mi": 1, "Gi": 1024}


def cpu_milli(value) -> float:
    text = str(value)
    if text.endswith("m"):
        return float(text[:-1])
    return float(text) * 1000


def memory_mi(value) -> float:
    text = str(value)
    for suffix, factor in MEMORY_UNITS.items():
        if text.endswith(suffix):
            return float(text[: -len(suffix)]) * factor
    raise ValueError(f"알 수 없는 Memory 단위: {text}")


def workload(doc: dict, source: str) -> dict:
    spec = doc["spec"]
    containers = spec["template"]["spec"].get("containers", [])
    totals = {"requests": [0.0, 0.0], "limits": [0.0, 0.0]}
    for container in containers:
        resources = container.get("resources", {})
        for kind, total in totals.items():
            values = resources.get(kind, {})
            total[0] += cpu_milli(values.get("cpu", 0))
            total[1] += memory_mi(values.get("memory", "0Mi"))
    if doc["kind"] == "Deployment":
        strategy = spec.get("strategy", {}).get("type", "RollingUpdate")
    else:
        strategy = "-"
    return {
        "name": doc["metadata"]["name"],
        "kind": doc["kind"],
        "strategy": strategy,
        "requests": tuple(totals["requests"]),
        "limits": tuple(totals["limits"]),
        "source": source,
    }


def load(root: Path) -> list[dict]:
    found: dict[str, dict] = {}
    files = sorted(root.glob("*/deploy/*.yaml")) + sorted(root.glob("k8s/*.yaml"))
    for path in files:
        from_template = path.parent.name == "deploy"
        for doc in yaml.safe_load_all(path.read_text()):
            if not doc or doc.get("kind") not in {"Deployment", "StatefulSet"}:
                continue
            item = workload(doc, str(path.relative_to(root)))
            current = found.get(item["name"])
            if current is None or (
                from_template and "/deploy/" not in current["source"]
            ):
                found[item["name"]] = item
    return list(found.values())


def fmt(pair) -> str:
    return f"{pair[0] / 1000:.3g} CPU / {pair[1] / 1024:.4g}Gi"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parent.parent
    )
    root = parser.parse_args().root.resolve()

    items = load(root)
    if not any(item["name"] == "workspace" for item in items):
        items.append(PLANNED_WORKSPACE)
        print(
            "workspace 매니페스트가 없어 계획 값(requests 500m/2Gi, limits 1400m/4Gi, Recreate)을 넣었습니다."
        )

    print(
        f"{'name':<16}{'kind':<13}{'strategy':<15}{'req cpu':>9}{'req mem':>9}{'lim cpu':>9}{'lim mem':>9}  source"
    )
    requests = [0.0, 0.0]
    limits = [0.0, 0.0]
    surge_requests = [0.0, 0.0]
    surge_limits = [0.0, 0.0]
    for item in sorted(items, key=lambda x: x["name"]):
        r, lim = item["requests"], item["limits"]
        print(
            f"{item['name']:<16}{item['kind']:<13}{item['strategy']:<15}"
            f"{r[0]:>8.0f}m{r[1]:>7.0f}Mi{lim[0]:>8.0f}m{lim[1]:>7.0f}Mi  {item['source']}"
        )
        for i in range(2):
            requests[i] += r[i]
            limits[i] += lim[i]
        if item["kind"] == "Deployment" and item["strategy"] != "Recreate":
            for i in range(2):
                surge_requests[i] += r[i]
                surge_limits[i] += lim[i]

    total_requests = [requests[i] + surge_requests[i] for i in range(2)]
    total_limits = [limits[i] + surge_limits[i] for i in range(2)]
    print()
    print(
        f"requests          {fmt(requests)}  (+surge {fmt(total_requests)})  한도 {fmt(REQUESTS_HARD)}"
    )
    print(
        f"limits            {fmt(limits)}  (+surge {fmt(total_limits)})  한도 {fmt(LIMITS_HARD)}"
    )

    ok = all(total_limits[i] <= LIMITS_HARD[i] for i in range(2)) and all(
        total_requests[i] <= REQUESTS_HARD[i] for i in range(2)
    )
    print("OK: 한도 안" if ok else "FAIL: 한도 초과")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
