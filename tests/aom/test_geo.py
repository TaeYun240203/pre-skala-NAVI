import asyncio

import httpx
import pytest
from aom import geo


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setenv("NCP_MAPS_KEY_ID", "maps-id")
    monkeypatch.setenv("NCP_MAPS_KEY", "maps-key")
    monkeypatch.setattr(geo, "_db_keys", {})


def result(kind, **land):
    return {"name": kind, "region": {"area1": {"name": "서울특별시"}, "area2": {"name": "강남구"},
                                       "area3": {"name": "역삼동"}, "area4": {"name": ""}}, "land": land}


def test_roadaddr_with_building(monkeypatch):
    def handler(request):
        assert request.method == "GET" and str(request.url).startswith(geo.URL)
        assert dict(request.url.params) == {"coords": "127.0,37.5", "orders": "roadaddr,addr,admcode", "output": "json"}
        assert request.headers["x-ncp-apigw-api-key-id"] == "maps-id"
        assert request.headers["x-ncp-apigw-api-key"] == "maps-key"
        assert request.extensions["timeout"]["read"] == 3
        return httpx.Response(200, json={"status": {"code": 0}, "results": [result("admcode"),
            result("roadaddr", name="강남대로", number1="396", number2="", addition0={"type": "building", "value": "강남역 빌딩"})]})

    monkeypatch.setattr(geo, "_transport", httpx.MockTransport(handler))
    assert asyncio.run(geo.address(37.5, 127.0)) == "서울특별시 강남구 역삼동 강남대로 396 (강남역 빌딩)"


def test_old_company_name_in_building(monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"status": {"code": 0}, "results": [
            result("roadaddr", name="판교로", number1="255", addition0={"type": "building", "value": "SK C&C 판교캠퍼스"})]})

    monkeypatch.setattr(geo, "_transport", httpx.MockTransport(handler))
    assert asyncio.run(geo.address(37.5, 127.0)) == "서울특별시 강남구 역삼동 판교로 255 (SK AX 판교캠퍼스)"


@pytest.mark.parametrize("results,expected", [
    ([result("admcode")], "서울특별시 강남구 역삼동"),
    ([result("admcode"), result("addr", number1="123", number2="4")], "서울특별시 강남구 역삼동 123-4"),
    ([], None),
])
def test_fallback(monkeypatch, results, expected):
    monkeypatch.setattr(geo, "_transport", httpx.MockTransport(
        lambda request: httpx.Response(200, json={"status": {"code": 0}, "results": results})))
    assert asyncio.run(geo.address(37.5, 127.0)) == expected


def test_no_results_status(monkeypatch):
    monkeypatch.setattr(geo, "_transport", httpx.MockTransport(
        lambda request: httpx.Response(200, json={"status": {"code": 3}, "results": [result("admcode")]})))
    assert asyncio.run(geo.address(37.5, 127.0)) is None


def test_no_key(monkeypatch):
    monkeypatch.delenv("NCP_MAPS_KEY_ID")

    async def missing(name):
        return None

    def unexpected(request):
        pytest.fail("키 없으면 HTTP 호출 없음")

    monkeypatch.setattr(geo.db, "get_config", missing)
    monkeypatch.setattr(geo, "_transport", httpx.MockTransport(unexpected))
    assert asyncio.run(geo.address(37.5, 127.0)) is None


@pytest.mark.parametrize("reply", [httpx.Response(503), httpx.Response(200, json={}),
                                   httpx.ReadTimeout("시간 초과"), httpx.ConnectError("접속 실패")])
def test_failure_returns_none(monkeypatch, reply):
    def handler(request):
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(geo, "_transport", httpx.MockTransport(handler))
    assert asyncio.run(geo.address(37.5, 127.0)) is None


def test_db_keys_cached(monkeypatch):
    monkeypatch.delenv("NCP_MAPS_KEY_ID")
    monkeypatch.delenv("NCP_MAPS_KEY")
    calls = []

    async def config(name):
        calls.append(name)
        return {"NCP_MAPS_KEY_ID": "db-id", "NCP_MAPS_KEY": "db-key"}[name]

    def handler(request):
        assert request.headers["x-ncp-apigw-api-key-id"] == "db-id"
        assert request.headers["x-ncp-apigw-api-key"] == "db-key"
        return httpx.Response(200, json={"status": {"code": 0}, "results": [result("admcode")]})

    monkeypatch.setattr(geo.db, "get_config", config)
    monkeypatch.setattr(geo, "_transport", httpx.MockTransport(handler))
    asyncio.run(geo.address(37.5, 127.0))
    asyncio.run(geo.address(37.6, 127.1))
    assert calls == ["NCP_MAPS_KEY_ID", "NCP_MAPS_KEY"]
