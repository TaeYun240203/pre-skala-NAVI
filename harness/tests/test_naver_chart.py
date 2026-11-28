from datetime import datetime

import httpx
import pytest

from harness import naver_chart
from harness.domain import KST

NOW = datetime(2026, 11, 29, 6, 50, tzinfo=KST)


@pytest.fixture(autouse=True)
def empty_cache():
    naver_chart._cache.clear()


def wire(body, requests):
    def respond(request):
        requests.append(request)
        return httpx.Response(200, json=body) if body is not None else httpx.Response(500)
    return httpx.MockTransport(respond)


async def test_daily_closes_sorted_and_cached():
    requests = []
    body = [{"localDate": "20261127", "closePrice": 179500.0, "openPrice": 171200.0},
            {"localDate": "20261126", "closePrice": 171500.0, "openPrice": 172900.0}]
    transport = wire(body, requests)
    first = await naver_chart.daily_closes("005930", NOW, transport=transport)
    again = await naver_chart.daily_closes("005930", NOW, transport=transport)
    assert first == again == [{"date": "2026-11-26", "close": 171500}, {"date": "2026-11-27", "close": 179500}]
    assert len(requests) == 1
    assert requests[0].url.path == "/chart/domestic/item/005930/day"
    assert requests[0].url.params["startDateTime"] == "202608290000"
    assert requests[0].url.params["endDateTime"] == "202611292359"


@pytest.mark.parametrize("body,error", [(None, httpx.HTTPStatusError), ([{"localDate": "x", "closePrice": 1}], ValueError)])
async def test_daily_closes_errors_are_not_cached(body, error):
    requests = []
    with pytest.raises(error):
        await naver_chart.daily_closes("005930", NOW, transport=wire(body, requests))
    assert naver_chart._cache == {}
