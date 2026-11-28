"""Keyless quotes from Daum Finance's web API (unofficial; it answers 403 without the Referer).

tradePrice includes NXT after-hours trades until 20:00 and tradeTime is the latest of those.
regularTradePrice is the KRX regular-session price, so after 15:30 it is that day's close.
"""

from datetime import datetime, time
from decimal import Decimal

import httpx
from pydantic import BaseModel, Field, ValidationError

from harness.domain import KST
from harness.kis import Quote

URL = "https://finance.daum.net/api/quotes/A{code}"
HEADERS = {"Referer": "https://finance.daum.net/"}
CLOSE = time(15, 30)


class DaumUnavailable(RuntimeError):
    pass


class DaumQuote(BaseModel):
    tradePrice: Decimal = Field(gt=0)
    regularTradePrice: Decimal | None = Field(default=None, gt=0)
    prevClosingPrice: Decimal = Field(gt=0)
    tradeDate: str
    tradeTime: str


def won(value: Decimal) -> int:
    if value != value.to_integral_value():
        raise ValueError("price is not whole won")
    return int(value)


class DaumClient:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.transport = transport

    async def quote(self, code: str) -> Quote:
        try:
            async with httpx.AsyncClient(transport=self.transport, headers=HEADERS,
                                         timeout=httpx.Timeout(10, connect=5)) as client:
                response = await client.get(URL.format(code=code))
                response.raise_for_status()
            data = DaumQuote.model_validate_json(response.content)
            traded = datetime.strptime(data.tradeDate + data.tradeTime, "%Y%m%d%H%M%S").replace(tzinfo=KST)
            close = datetime.combine(traded.date(), CLOSE, KST)
            if data.regularTradePrice is None and traded > close:
                raise DaumUnavailable("Daum quote has no regular-session price after the close")
            price = data.regularTradePrice if data.regularTradePrice is not None else data.tradePrice
            return Quote(won(price), won(data.prevClosingPrice), min(traded, close))
        except httpx.HTTPError as error:
            raise DaumUnavailable(f"Daum HTTP request failed ({type(error).__name__})") from None
        except (ValidationError, ValueError):
            raise DaumUnavailable("Daum returned an invalid quote response") from None
