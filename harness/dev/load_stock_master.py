"""DATABASE_URL=postgresql://... python dev/load_stock_master.py"""

import io
import os
import re
import sys
import zipfile
from pathlib import Path

import anyio
import asyncpg
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from harness.store import migrate

MASTERS = (("KOSPI", "kospi_code", 228), ("KOSDAQ", "kosdaq_code", 222))


def parse_master(content: bytes, tail_size: int) -> list[tuple[str, str, str]]:
    rows = []
    for line in content.decode("cp949").splitlines():
        # Official scripts slice decoded text including its normalized trailing newline.
        row = line + "\n"
        if len(row) <= 21 + tail_size:
            raise ValueError("stock master row is shorter than the official fixed-width layout")
        prefix = row[:-tail_size]
        code, standard, name = prefix[:9].strip(), prefix[9:21].strip(), prefix[21:].strip()
        if re.fullmatch(r"[0-9]{6}", code) is None:
            continue
        if not name or len(standard) != 12:
            raise ValueError("stock master row has invalid name/standard code")
        rows.append((code, name, standard))
    if not rows:
        raise ValueError("stock master contains no six-digit listed stocks")
    return rows


async def load(url: str) -> int:
    count = 0
    async with httpx.AsyncClient(timeout=60) as client, asyncpg.create_pool(
        url, min_size=1, max_size=2, timeout=5, command_timeout=30,
    ) as pool:
        async with pool.acquire() as conn:
            await migrate(conn)
            async with conn.transaction():
                for market, filename, tail_size in MASTERS:
                    response = await client.get(f"https://new.real.download.dws.co.kr/common/master/{filename}.mst.zip")
                    response.raise_for_status()
                    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                        rows = parse_master(archive.read(filename + ".mst"), tail_size)
                    await conn.executemany("""INSERT INTO harness.stock_master (code,name,standard_code,market)
                        VALUES ($1,$2,$3,$4) ON CONFLICT (code) DO UPDATE SET
                        name=EXCLUDED.name, standard_code=EXCLUDED.standard_code,market=EXCLUDED.market,updated_at=now()""",
                                           [(code, name, standard, market) for code, name, standard in rows])
                    count += len(rows)
    return count


def main() -> int:
    url = os.environ.get("HARNESS_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        print("FAIL set DATABASE_URL or HARNESS_DATABASE_URL")
        return 1
    try:
        count = anyio.run(load, url)
    except (httpx.HTTPError, asyncpg.PostgresError, OSError, ValueError, zipfile.BadZipFile) as error:
        print(f"FAIL stock master load ({type(error).__name__})")
        return 1
    print(f"PASS {count} stock master rows upserted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
