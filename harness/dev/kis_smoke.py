"""DATABASE_URL=postgresql://... python dev/kis_smoke.py --code 005930"""

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

import anyio
import asyncpg
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from harness.config import ConfigurationError, Settings
from harness.domain import KST
from harness.kis import KisClient, KisUnavailable
from harness.store import migrate


async def smoke(code: str) -> str:
    settings = Settings.from_env()
    async with asyncpg.create_pool(settings.database_url, min_size=1, max_size=2, timeout=5, command_timeout=5) as pool:
        async with pool.acquire() as conn:
            await migrate(conn)
        quote = await KisClient(pool, settings, clock=lambda: datetime.now(KST)).quote(code)
    return f"PASS {code} {quote.price:,}원 {quote.change_pct:.1f}% {quote.as_of.isoformat()}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code", default="005930")
    code = parser.parse_args().code
    if not os.environ.get("HARNESS_KIS_APP_KEY"):
        print("SKIP no HARNESS_KIS_APP_KEY")
        return 0
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        print("FAIL code must have six digits")
        return 1
    try:
        result = anyio.run(smoke, code)
    except KisUnavailable as error:
        print(f"FAIL {error}")
        return 1
    except (ConfigurationError, ValidationError, asyncpg.PostgresError, OSError, TimeoutError) as error:
        print(f"FAIL configuration/database ({type(error).__name__})")
        return 1
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
