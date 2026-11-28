"""위치를 주소로 바꾼다. 실패하면 좌표만 쓴다."""

import logging
import os

import httpx
from pydantic import BaseModel, Field

from aom import db

log = logging.getLogger("aom")
URL = "https://maps.apigw.ntruss.com/map-reversegeocode/v2/gc"
_db_keys: dict[str, str | None] = {}
RENAMED = {"SK C&C": "SK AX"}  # 지도 건물명이 바뀌기 전 회사 이름으로 남아 있다
_transport: httpx.AsyncBaseTransport | None = None


class Name(BaseModel):
    name: str = ""


class Region(BaseModel):
    area1: Name = Field(default_factory=Name)
    area2: Name = Field(default_factory=Name)
    area3: Name = Field(default_factory=Name)


class Addition(BaseModel):
    value: str = ""


class Land(BaseModel):
    name: str = ""
    number1: str = ""
    number2: str = ""
    addition0: Addition = Field(default_factory=Addition)


class Result(BaseModel):
    name: str
    region: Region = Field(default_factory=Region)
    land: Land = Field(default_factory=Land)


class Status(BaseModel):
    code: int


class Response(BaseModel):
    status: Status
    results: list[Result] = Field(default_factory=list)


async def address(lat: float, lng: float) -> str | None:
    """NAVER 역지오코딩. 키·응답 오류는 흐름을 막지 않는다."""
    try:
        keys = []
        for name in ("NCP_MAPS_KEY_ID", "NCP_MAPS_KEY"):
            key = os.environ.get(name)
            if not key:
                _db_keys[name] = _db_keys.get(name) or await db.get_config(name)
                key = _db_keys[name]
            if not key:
                log.warning("역지오코딩 키 없음 (%s)", name)
                return None
            keys.append(key)
        async with httpx.AsyncClient(timeout=3, transport=_transport) as client:
            r = await client.get(URL, params={"coords": f"{lng},{lat}", "orders": "roadaddr,addr,admcode", "output": "json"},
                                 headers={"x-ncp-apigw-api-key-id": keys[0], "x-ncp-apigw-api-key": keys[1]})
            r.raise_for_status()
            response = Response.model_validate(r.json())
        if response.status.code != 0:
            log.warning("역지오코딩 상태 오류 (%s)", response.status.code)
            return None
        for order in ("roadaddr", "addr", "admcode"):
            for result in response.results:
                if result.name != order:
                    continue
                text = " ".join(a.name for a in (result.region.area1, result.region.area2, result.region.area3) if a.name)
                if not text:
                    continue
                land = result.land
                match order:
                    case "roadaddr":
                        text = " ".join(p for p in (text, land.name, land.number1) if p)
                        if building := land.addition0.value:
                            for old, new in RENAMED.items():
                                building = building.replace(old, new)
                            text += f" ({building})"
                    case "addr":
                        if land.number1:
                            text += f" {land.number1}" + (f"-{land.number2}" if land.number2 else "")
                    case "admcode":
                        return text
                return text
        log.warning("역지오코딩 결과 없음")
    except Exception:
        log.warning("역지오코딩 실패", exc_info=True)
    return None
