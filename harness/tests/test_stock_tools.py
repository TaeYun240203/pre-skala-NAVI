import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import anyio
import httpx
import pytest
import pytest_asyncio

from harness.config import Settings
from harness.domain import KST
from harness.kis import KisClient
from harness.stock_tools import register
from harness.tools import ToolRegistry

NOW = datetime(2026, 11, 30, 15, 35, tzinfo=KST)
SETTINGS = Settings(database_url="unused", llm_provider="scripted", kis_app_key="test-key", kis_app_secret="test-secret")
TEXT = "Navi · 오늘 회사에서 들은 삼성전자\n15:30 종가 68,000원, 전일 종가보다 3.2% 하락했어요."


def ctx(trigger="t_1", user="u_1"):
    return SimpleNamespace(user_id=user, run_id="r_1", anchor_trigger_id=trigger, trigger_ids=(trigger,), triggers=())


class Wire:
    def __init__(self):
        self.now, self.price, self.prev = NOW, 68000, 70248
        self.hour, self.day, self.failure, self.chart_price = "153000", "20261130", None, None
        self.requests = []
        self.transport = httpx.MockTransport(self.respond)

    def respond(self, request):
        self.requests.append(request)
        if request.url.host == "finance.daum.net":
            assert request.url.path == "/api/quotes/A005930" and request.headers["referer"] == "https://finance.daum.net/"
            if self.failure == "http":
                return httpx.Response(500, json={"code": 500, "message": "Internal Server Error"})
            return httpx.Response(200, json={
                "symbolCode": "A005930", "name": "삼성전자", "tradePrice": self.price + 400.0,
                "regularTradePrice": None if self.failure == "no_regular" else float(self.price),
                "prevClosingPrice": float(self.prev), "tradeDate": self.day, "tradeTime": self.hour})
        if request.url.path == "/oauth2/tokenP":
            assert request.method == "POST"
            assert json.loads(request.content) == {"grant_type": "client_credentials", "appkey": "test-key", "appsecret": "test-secret"}
            return httpx.Response(200, json={"access_token": "test-token", "token_type": "Bearer", "expires_in": 86400,
                                           "access_token_token_expired": (self.now + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")})
        assert request.headers["authorization"] == "Bearer test-token"
        assert request.headers["appkey"] == "test-key" and request.headers["appsecret"] == "test-secret"
        assert request.headers["custtype"] == "P"
        assert request.url.params["FID_COND_MRKT_DIV_CODE"] == "J"
        assert request.url.params["FID_INPUT_ISCD"] == "005930"
        if self.failure == "http":
            return httpx.Response(503)
        if self.failure == "api":
            return httpx.Response(200, json={"rt_cd": "1", "msg_cd": "ERROR", "msg1": "request failed"})
        if self.failure == "shape":
            return httpx.Response(200, json={"rt_cd": "0", "output": {"stck_prpr": "bad"}})
        if request.url.path.endswith("/inquire-price"):
            assert request.headers["tr_id"] == "FHKST01010100"
            return httpx.Response(200, json={"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.", "output": {
                "stck_prpr": str(self.price), "prdy_vrss": str(self.price - self.prev), "prdy_vrss_sign": "5",
                "prdy_ctrt": "-3.20", "stck_sdpr": "99999"}})
        assert request.url.path.endswith("/inquire-time-itemchartprice")
        assert request.headers["tr_id"] == "FHKST03010200"
        assert request.url.params["FID_PW_DATA_INCU_YN"] == "N"
        return httpx.Response(200, json={"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상처리 되었습니다.",
            "output1": {"stck_prdy_clpr": str(self.prev), "hts_kor_isnm": "삼성전자", "stck_prpr": str(self.price)},
            "output2": [{"stck_bsop_date": self.day, "stck_cntg_hour": self.hour,
                         "stck_prpr": str(self.chart_price or self.price), "cntg_vol": "100"}]})

    @property
    def token_calls(self):
        return sum(r.url.path == "/oauth2/tokenP" for r in self.requests)


@pytest_asyncio.fixture
async def stocks(pool):
    async with pool.acquire() as conn:
        await conn.execute("""INSERT INTO harness.stock_master (code,name,market) VALUES
            ('005930','삼성전자','KOSPI'), ('005935','삼성전자우','KOSPI'), ('000660','SK하이닉스','KOSPI')""")


@pytest.fixture
def wire():
    return Wire()


@pytest.fixture
def registry(pool, stocks, wire):
    registry = ToolRegistry()
    register(registry, pool=pool, settings=SETTINGS, clock=lambda: wire.now, transport=wire.transport)
    return registry


async def watch(registry, user="u_1"):
    return await registry.dispatch(ctx(user=user), "stock_watch", {"name": "삼성전자", "heard_context": "회사에서"})


async def test_watch_exact_match_creates_one_weekday_schedule(registry, wire, pool):
    await watch(registry)
    wire.now += timedelta(minutes=3)
    result = await watch(registry)
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM harness.schedules")
        watches = await conn.fetch("SELECT * FROM harness.stock_watches")
    assert result.data["code"] == "005930" and len(rows) == len(watches) == 1
    assert result.data["chart_url"] == "https://m.stock.naver.com/fchart/domestic/stock/005930"
    assert rows[0]["repeat"] == "weekdays" and rows[0]["next_at"] == datetime(2026, 12, 1, 15, 35, tzinfo=KST)
    assert watches[0]["trigger_id"] == "t_1" and watches[0]["schedule_id"] == rows[0]["schedule_id"]
    assert watches[0]["seen_at"] == NOW + timedelta(minutes=3)


@pytest.mark.parametrize("name,codes", [("삼성", ["005930", "005935"]), ("전자", ["005930", "005935"])])
async def test_ambiguous_name_returns_candidates_without_saving(registry, pool, name, codes):
    result = await registry.dispatch(ctx(), "stock_watch", {"name": name})
    assert result.data["saved"] is False and [c["code"] for c in result.data["candidates"]] == codes
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM harness.stock_watches") == 0
        assert await conn.fetchval("SELECT count(*) FROM harness.schedules") == 0


@pytest.mark.parametrize("name", ["없는회사", "%", "_"])
async def test_unknown_name_does_not_act_as_sql_wildcard(registry, name):
    assert (await registry.dispatch(ctx(), "stock_watch", {"name": name})).is_error


async def test_unique_contains_name_resolves(registry):
    result = await registry.dispatch(ctx(), "stock_watch", {"name": "하이닉스"})
    assert result.data["saved"] is True and result.data["code"] == "000660"


async def test_drop_returns_complete_lock_screen_text(registry, pool):
    await watch(registry)
    result = await registry.dispatch(ctx(), "stock_check", {"code": "005930"})
    assert not result.is_error, result.text
    assert result.data["should_alert"] is True and result.data["notify_text"] == TEXT
    assert result.data["price"] == 68000 and result.data["prev_close"] == 70248
    assert result.data["change_pct"] == pytest.approx(-3.2000911058)
    assert result.data["as_of"] == "2026-11-30T15:30:00.000+09:00"
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM harness.stock_alerts") == 1


@pytest.mark.parametrize("price", [70248, 71000])
async def test_flat_or_rising_price_sends_nothing(registry, wire, pool, price):
    wire.price = price
    await watch(registry)
    result = await registry.dispatch(ctx(), "stock_check", {"code": "005930"})
    assert result.data["should_alert"] is False and result.data["notify_text"] is None
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM harness.stock_alerts") == 0


async def test_same_trigger_replays_original_price_but_other_trigger_is_silent(registry, wire):
    await watch(registry)
    first = await registry.dispatch(ctx(), "stock_check", {"code": "005930"})
    wire.price = 67000
    retry = await registry.dispatch(ctx(), "stock_check", {"code": "005930"})
    other = await registry.dispatch(ctx("t_2"), "stock_check", {"code": "005930"})
    assert retry == first and other.data["should_alert"] is False
    assert len(wire.requests) == 3


async def test_user_watches_and_alerts_are_isolated(registry):
    await watch(registry)
    await registry.dispatch(ctx(), "stock_check", {"code": "005930"})
    unknown = await registry.dispatch(ctx(user="u_2"), "stock_check", {"code": "005930"})
    await watch(registry, "u_2")
    theirs = await registry.dispatch(ctx(user="u_2"), "stock_check", {"code": "005930"})
    assert unknown.is_error and theirs.data["should_alert"] is True


@pytest.mark.parametrize("failure", ["http", "api", "shape"])
async def test_kis_failures_return_error_without_alert(registry, wire, pool, failure):
    wire.failure = failure
    await watch(registry)
    result = await registry.dispatch(ctx(), "stock_check", {"code": "005930"})
    assert result.is_error and result.text.startswith("kis_unavailable:")
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM harness.stock_alerts") == 0


KEYLESS = SETTINGS.model_copy(update={"kis_app_key": None, "kis_app_secret": None})


@pytest.mark.parametrize("keys", [{"kis_app_key": None}, {"kis_app_secret": None}])
async def test_without_kis_keys_quotes_come_from_daum(pool, stocks, wire, keys):
    wire.hour = "195900"
    registry = ToolRegistry()
    register(registry, pool=pool, settings=SETTINGS.model_copy(update=keys), clock=lambda: NOW, transport=wire.transport)
    await watch(registry)
    result = await registry.dispatch(ctx(), "stock_check", {"code": "005930"})
    assert result.data["notify_text"] == TEXT and result.data["price"] == 68000
    assert result.data["as_of"] == "2026-11-30T15:30:00.000+09:00"
    assert {r.url.host for r in wire.requests} == {"finance.daum.net"}


@pytest.mark.parametrize("hour,day,alert", [("140000", "20261130", True), ("195900", "20261127", False)])
async def test_daum_intraday_time_and_stale_trading_day(pool, stocks, wire, hour, day, alert):
    wire.hour, wire.day = hour, day
    registry = ToolRegistry()
    register(registry, pool=pool, settings=KEYLESS, clock=lambda: NOW, transport=wire.transport)
    await watch(registry)
    result = await registry.dispatch(ctx(), "stock_check", {"code": "005930"})
    assert result.data["should_alert"] is alert
    if alert:
        assert result.data["notify_text"] == TEXT.replace("15:30 종가", "14:00 기준")


@pytest.mark.parametrize("failure,hour", [("http", "153000"), ("no_regular", "195900")])
async def test_daum_failures_return_error_without_alert(pool, stocks, wire, failure, hour):
    wire.failure, wire.hour = failure, hour
    registry = ToolRegistry()
    register(registry, pool=pool, settings=KEYLESS, clock=lambda: NOW, transport=wire.transport)
    await watch(registry)
    result = await registry.dispatch(ctx(), "stock_check", {"code": "005930"})
    assert result.is_error and result.text.startswith("daum_unavailable:")
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM harness.stock_alerts") == 0


async def test_token_is_reused_in_memory_and_after_client_restart(pool, wire):
    first = KisClient(pool, SETTINGS, clock=lambda: wire.now, transport=wire.transport)
    await first.quote("005930")
    await first.quote("005930")
    await KisClient(pool, SETTINGS, clock=lambda: wire.now, transport=wire.transport).quote("005930")
    assert wire.token_calls == 1
    wire.now += timedelta(days=1)
    await first.quote("005930")
    assert wire.token_calls == 2


async def test_concurrent_clients_issue_only_one_token(pool, wire):
    clients = [KisClient(pool, SETTINGS, clock=lambda: NOW, transport=wire.transport) for _ in range(2)]
    async with anyio.create_task_group() as tasks:
        for client in clients:
            tasks.start_soon(client.quote, "005930")
    assert wire.token_calls == 1


async def test_mock_environment_uses_virtual_host(pool, wire):
    await KisClient(pool, SETTINGS.model_copy(update={"kis_env": "mock"}), clock=lambda: NOW, transport=wire.transport).quote("005930")
    assert all(r.url.host == "openapivts.koreainvestment.com" and r.url.port == 29443 for r in wire.requests)


@pytest.mark.parametrize("hour,day", [("140000", "20261130"), ("153000", "20261127")])
async def test_intraday_time_and_stale_trading_day(registry, wire, hour, day):
    wire.hour, wire.day = hour, day
    await watch(registry)
    result = await registry.dispatch(ctx(), "stock_check", {"code": "005930"})
    assert result.data["should_alert"] is (day == "20261130")
    if day == "20261130":
        assert result.data["notify_text"] == TEXT.replace("15:30 종가", "14:00 기준")


async def test_disagreeing_quote_minute_is_an_error(registry, wire):
    wire.chart_price = 67900
    await watch(registry)
    result = await registry.dispatch(ctx(), "stock_check", {"code": "005930"})
    assert result.is_error and result.text.startswith("kis_unavailable:")


@pytest.mark.parametrize("threshold,expected", [(3.0, True), (3.3, False)])
async def test_configured_drop_threshold(pool, stocks, wire, threshold, expected):
    registry = ToolRegistry()
    register(registry, pool=pool, settings=SETTINGS.model_copy(update={"stock_drop_pct": threshold}), clock=lambda: NOW, transport=wire.transport)
    await watch(registry)
    result = await registry.dispatch(ctx(), "stock_check", {"code": "005930"})
    assert result.data["should_alert"] is expected
