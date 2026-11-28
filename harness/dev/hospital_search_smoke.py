"""Run from harness: python dev/hospital_search_smoke.py '서울 종로구 세종대로 1' [YYYY-MM-DD]."""

import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import anyio

from harness.config import Settings
from harness.domain import KST
from harness.hospital_search import SearchUnavailable, search_clinics


async def main() -> None:
    if not os.environ.get("OPENAI_API_KEY"):
        print("SKIP no OPENAI_API_KEY")
        return
    if len(sys.argv) < 2:
        print("FAIL provide an address and optionally YYYY-MM-DD")
        raise SystemExit(1)
    try:
        day = datetime.strptime(sys.argv[2], "%Y-%m-%d").date() if len(sys.argv) > 2 else (datetime.now(KST) + timedelta(days=1)).date()
        settings = Settings(database_url="unused", llm_provider="none",
                            openai_model=os.environ.get("HARNESS_OPENAI_MODEL", "gpt-6.1-sol"),
                            **({"search_model": os.environ["HARNESS_SEARCH_MODEL"]} if "HARNESS_SEARCH_MODEL" in os.environ else {}))
        clinics = await search_clinics(sys.argv[1], "정형외과", "발목", day, settings=settings)
    except (SearchUnavailable, ValueError) as error:
        print(f"FAIL {error}")
        raise SystemExit(1) from error
    if not clinics:
        print("FAIL no source-backed clinic found")
        raise SystemExit(1)
    print(f"PASS {len(clinics)} clinic(s), {day.isoformat()}")
    for clinic in clinics:
        print(clinic.model_dump_json())


if __name__ == "__main__":
    anyio.run(main)
