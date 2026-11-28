"""Keyless daily prices from Naver Securities' chart API (unofficial, undocumented) for the app's stock card.

closePrice includes NXT after-hours trades, so the last point can differ from the KRX regular close.
"""

import time
from datetime import datetime, timedelta

import httpx
from pydantic import BaseModel, Field, TypeAdapter

URL = "https://api.stock.naver.com/chart/domestic/item/{code}/day"
DAYS = 92
CACHE_S = 60.0


class Day(BaseModel):
    localDate: str = Field(pattern=r"^[0-9]{8}$")
    closePrice: float = Field(gt=0)


DAYS_ADAPTER = TypeAdapter(list[Day])
_cache: dict[str, tuple[float, list[dict]]] = {}


async def daily_closes(code: str, now: datetime, *, transport: httpx.AsyncBaseTransport | None = None) -> list[dict]:
    cached = _cache.get(code)
    if cached is not None and time.monotonic() - cached[0] < CACHE_S:
        return cached[1]
    params = {"startDateTime": (now - timedelta(days=DAYS)).strftime("%Y%m%d0000"),
              "endDateTime": now.strftime("%Y%m%d2359")}
    async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(5, connect=3)) as client:
        response = await client.get(URL.format(code=code), params=params)
        response.raise_for_status()
    days = sorted(DAYS_ADAPTER.validate_json(response.content), key=lambda day: day.localDate)
    points = [{"date": f"{d.localDate[:4]}-{d.localDate[4:6]}-{d.localDate[6:]}", "close": round(d.closePrice)}
              for d in days]
    _cache[code] = (time.monotonic(), points)
    return points
