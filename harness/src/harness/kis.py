"""KIS REST quotes; wire fields follow the official open-trading-api samples.

inquire-price has no timestamp or explicit previous close. The same stock's
day-minute chart supplies stck_prdy_clpr and a dated, priced execution minute.
Never substitute the request clock or stck_sdpr (adjustable base price) for them.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

import asyncpg
import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from harness.config import Settings
from harness.domain import KST


class KisUnavailable(RuntimeError):
    """A safe, secret-free failure suitable for a tool result."""


class Token(BaseModel):
    model_config = ConfigDict(frozen=True)
    access_token: str = Field(min_length=1, repr=False)
    access_token_token_expired: str
    expires_in: int = Field(gt=0)


class Price(BaseModel):
    model_config = ConfigDict(frozen=True)
    stck_prpr: int = Field(gt=0)
    prdy_vrss: int
    prdy_ctrt: Decimal
    stck_sdpr: int


class PriceResponse(BaseModel):
    rt_cd: str
    output: Price


class ChartHead(BaseModel):
    stck_prdy_clpr: int = Field(gt=0)


class Bar(BaseModel):
    stck_bsop_date: str
    stck_cntg_hour: str
    stck_prpr: int = Field(gt=0)


class ChartResponse(BaseModel):
    rt_cd: str
    output1: ChartHead
    output2: list[Bar] = Field(min_length=1)


@dataclass(frozen=True, slots=True)
class Quote:
    price: int
    prev_close: int
    as_of: datetime

    @property
    def change_pct(self) -> Decimal:
        return (Decimal(self.price) - self.prev_close) * 100 / self.prev_close


class KisClient:
    """Caches tokens in memory and Postgres; a DB lock serializes issuance across instances."""

    def __init__(self, pool: asyncpg.Pool, settings: Settings, *, clock: Callable[[], datetime],
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.pool, self.settings, self.clock, self.transport = pool, settings, clock, transport
        self.base = {"real": "https://openapi.koreainvestment.com:9443",
                     "mock": "https://openapivts.koreainvestment.com:29443"}[settings.kis_env]
        fingerprint = f"{settings.kis_env}:{settings.kis_app_key}:{settings.kis_app_secret}"
        self.cache_key = hashlib.sha256(fingerprint.encode()).hexdigest()
        self._token: tuple[str, datetime] | None = None

    async def _access_token(self, client: httpx.AsyncClient) -> str:
        now = self.clock()
        valid_after = now + timedelta(seconds=30)
        if self._token is not None and self._token[1] > valid_after:
            return self._token[0]
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", self.cache_key)
            row = await conn.fetchrow("SELECT * FROM harness.kis_tokens WHERE cache_key=$1", self.cache_key)
            if row is not None and row["expires_at"] > valid_after:
                self._token = (row["access_token"], row["expires_at"])
            else:
                response = await client.post(self.base + "/oauth2/tokenP", json={
                    "grant_type": "client_credentials", "appkey": self.settings.kis_app_key,
                    "appsecret": self.settings.kis_app_secret,
                })
                response.raise_for_status()
                token = Token.model_validate_json(response.content)
                expires = min(datetime.strptime(token.access_token_token_expired, "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST),
                              now + timedelta(seconds=token.expires_in))
                if expires <= valid_after:
                    raise KisUnavailable("KIS returned an expired access token")
                await conn.execute("""INSERT INTO harness.kis_tokens VALUES ($1,$2,$3)
                    ON CONFLICT (cache_key) DO UPDATE SET access_token=$2, expires_at=$3""",
                                   self.cache_key, token.access_token, expires)
                self._token = (token.access_token, expires)
        return self._token[0]

    async def quote(self, code: str) -> Quote:
        if not self.settings.kis_app_key or not self.settings.kis_app_secret:
            raise KisUnavailable("set HARNESS_KIS_APP_KEY and HARNESS_KIS_APP_SECRET")
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=httpx.Timeout(10, connect=5)) as client:
                token = await self._access_token(client)
                headers = {"authorization": f"Bearer {token}", "appkey": self.settings.kis_app_key,
                           "appsecret": self.settings.kis_app_secret, "custtype": "P",
                           "content-type": "application/json; charset=utf-8", "tr_id": "FHKST01010100"}
                params = {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": code}
                response = await client.get(self.base + "/uapi/domestic-stock/v1/quotations/inquire-price",
                                            headers=headers, params=params)
                response.raise_for_status()
                price = PriceResponse.model_validate_json(response.content)
                now = self.clock().astimezone(KST)
                response = await client.get(self.base + "/uapi/domestic-stock/v1/quotations/inquire-time-itemchartprice",
                                            headers={**headers, "tr_id": "FHKST03010200"}, params={
                                                **params, "FID_INPUT_HOUR_1": min(now.strftime("%H%M%S"), "153000"),
                                                "FID_PW_DATA_INCU_YN": "N", "FID_ETC_CLS_CODE": "",
                                            })
                response.raise_for_status()
                chart = ChartResponse.model_validate_json(response.content)
                if price.rt_cd != "0" or chart.rt_cd != "0":
                    raise KisUnavailable("KIS rejected the quote request")
                latest = max(chart.output2, key=lambda bar: (bar.stck_bsop_date, bar.stck_cntg_hour))
                as_of = datetime.strptime(latest.stck_bsop_date + latest.stck_cntg_hour, "%Y%m%d%H%M%S").replace(tzinfo=KST)
                if latest.stck_prpr != price.output.stck_prpr or as_of > now:
                    raise KisUnavailable("KIS price and timestamped minute disagree; no alert")
                return Quote(price.output.stck_prpr, chart.output1.stck_prdy_clpr, as_of)
        except httpx.HTTPError as error:
            raise KisUnavailable(f"KIS HTTP request failed ({type(error).__name__})") from None
        except (ValidationError, ValueError):
            raise KisUnavailable("KIS returned an invalid quote/token response") from None
