"""python dev/daum_smoke.py --code 005930 : one keyless Daum Finance quote; prints PASS or FAIL <reason>."""

import argparse
import sys
from pathlib import Path

import anyio

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from harness.daum import DaumClient, DaumUnavailable


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code", default="005930")
    code = parser.parse_args().code
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        print("FAIL code must have six digits")
        return 1
    try:
        quote = anyio.run(DaumClient().quote, code)
    except DaumUnavailable as error:
        print(f"FAIL {error}")
        return 1
    print(f"PASS {code} {quote.price:,}원 prev {quote.prev_close:,}원 {quote.change_pct:.1f}% {quote.as_of.isoformat()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
