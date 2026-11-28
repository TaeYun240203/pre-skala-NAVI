"""route_options over fake NAVER / ODsay HTTP (httpx.MockTransport) and a fixture-made `aom.locations`."""

from datetime import datetime, timedelta

import httpx
import pytest
from test_aom_tools import add_location, aom_schema, ctx  # noqa: F401  (aom_schema is a fixture)

from harness import store
from harness.adapters import maps
from harness.config import Settings
from harness.domain import KST
from harness.tools import ToolRegistry, ToolSpec

T0 = datetime(2026, 11, 29, 18, 30, tzinfo=KST)
ARRIVE_BY = (T0 + timedelta(minutes=15)).isoformat()
KEYS = maps.Keys(ncp_id="id", ncp_key="key", odsay="od")

STATIONS = {"result": {"station": [
    {"stationName": "삼성중앙", "x": 127.0533, "y": 37.5130, "laneName": "9호선"},
    {"stationName": "삼성", "x": 127.0631, "y": 37.5088, "laneName": "수도권 2호선"},
]}}
TRANSIT = {"result": {"path": [
    {"pathType": 1, "info": {"totalTime": 12, "payment": 1400, "busTransitCount": 0, "subwayTransitCount": 1, "totalWalk": 300},
     "subPath": [{"trafficType": 3, "sectionTime": 4},
                 {"trafficType": 1, "lane": [{"name": "수도권 2호선"}], "startName": "강남", "endName": "삼성",
                  "startID": 222, "endID": 219, "sectionTime": 5, "intervalTime": 6,
                  "passStopList": {"stations": [{"x": 127.0276, "y": 37.498}, {"x": 127.0364, "y": 37.5006}, {"x": 127.0631, "y": 37.5088}]}},
                 {"trafficType": 3, "sectionTime": 3}]},
    {"pathType": 2, "info": {"totalTime": 17, "payment": 1500, "busTransitCount": 1, "subwayTransitCount": 0, "totalWalk": 200},
     "subPath": [{"trafficType": 3, "sectionTime": 2},
                 {"trafficType": 2, "lane": [{"busNo": "146", "busID": 100}], "startName": "강남역", "endName": "삼성역",
                  "sectionTime": 14, "intervalTime": 12},
                 {"trafficType": 3, "sectionTime": 1}]},
    {"pathType": 1, "info": {"totalTime": 30, "payment": 1400, "busTransitCount": 0, "subwayTransitCount": 2, "totalWalk": 100},
     "subPath": []},
]}}
SCHEDULE = {"result": {"notificationCode": 0, "path": [{"info": {"departureTime": "18:41:00", "arrivalTime": "18:46:00"}}]}}
BUS_LINE = {"result": {"busNo": "146", "busFirstTime": "04:00", "busLastTime": "22:40", "busInterval": "12", "bus_Interval_Sun": "10"}}
QUOTA = {"error": [{"code": "429", "message": "Daily quota exceeded"}]}
DRIVING = {"code": 0, "route": {"trafast": [{
    "summary": {"distance": 4300, "duration": 720000, "taxiFare": 7800},
    "path": [[127.0276, 37.4979], [127.04, 37.5], [127.0631, 37.5088]],
    "section": [{"name": "테헤란로", "congestion": 3}, {"name": "영동대로", "congestion": 1}],
}]}}


class FakeMaps:
    def __init__(self, **overrides) -> None:
        self.replies = {
            "/v1/api/searchStation": (200, STATIONS), "/v1/api/searchPubTransPathT": (200, TRANSIT),
            "/v1/api/subwayPathSchedule": (200, SCHEDULE), "/v1/api/busLaneDetail": (200, BUS_LINE),
            "/map-direction/v1/driving": (200, DRIVING),
            "/map-geocode/v2/geocode": (200, {"addresses": [
                {"roadAddress": "서울특별시 송파구 올림픽로 300 롯데월드타워", "x": "127.1025", "y": "37.5126"}]}),
        } | overrides
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status, body = self.replies[request.url.path]
        return httpx.Response(status, json=body)

    def params(self, path: str) -> dict:
        return dict(next(r for r in self.requests if r.url.path == path).url.params)


def registry_with(pool, fake: FakeMaps, keys: maps.Keys = KEYS, now: datetime = T0) -> ToolRegistry:
    registry = ToolRegistry()
    handler = maps.make_route_options(pool, keys, lambda: now, transport=httpx.MockTransport(fake))
    registry.add(ToolSpec("route_options", "", maps.ROUTE_OPTIONS_SCHEMA, handler))
    return registry


@pytest.fixture(autouse=True)
def fresh_cache():
    maps.CACHE.clear()


@pytest.fixture
async def gangnam(aom_schema):  # noqa: F811
    await add_location(aom_schema, "u_1", T0 - timedelta(minutes=1), 37.4979, 127.0276)
    return aom_schema


async def options(registry, user_id="u_1", **args):
    return await registry.dispatch(ctx(user_id), "route_options", {"destination": "삼성역", "arrive_by": ARRIVE_BY, **args})


def labels(result) -> list[str]:
    return [row["label"] for row in result.data["options"]]


def picked(result) -> str:
    return next(row["label"] for row in result.data["options"] if row["id"] == result.data["recommended"])


async def test_registered_only_with_keys(pool):
    registry = ToolRegistry()
    maps.register(registry, pool=pool, settings=None, clock=lambda: T0)
    assert registry.get("route_options") is None
    maps.register(registry, pool=pool, settings=Settings(database_url="x", llm_provider="none", odsay_api_key="od"), clock=lambda: T0)
    assert registry.get("route_options") is not None


async def test_from_gps_taxi_is_the_only_on_time_option(gangnam):
    fake = FakeMaps()
    result = await options(registry_with(gangnam, fake))
    assert not result.is_error, result.text
    assert result.data["origin"]["source"] == "gps" and result.data["origin"]["age_seconds"] == 60
    assert result.data["destination"] == {"name": "삼성역(수도권 2호선)", "lat": 37.5088, "lng": 127.0631, "source": "odsay_station"}
    assert labels(result) == ["택시", "지하철", "버스"]  # by arrival; the slower second subway path is dropped
    taxi, subway, bus = result.data["options"]
    assert (taxi["minutes"], taxi["cost_won"], taxi["late_min"]) == (15, 7800, 0)
    assert taxi["arrive_at"] == "2026-11-29T18:45:00.000+09:00" and "테헤란로" in taxi["detail"]
    assert (subway["minutes"], subway["late_min"], subway["cost_won"]) == (19, 4, 1400)  # walk 4, train 18:41-18:46, walk 3
    assert (bus["minutes"], bus["late_min"]) == (22, 7)  # walk 2, half the Sunday headway, ride 14, walk 1
    assert subway["detail"].startswith("수도권 2호선 강남 18:41 출발 → 삼성 18:46 도착")
    assert bus["detail"].startswith("146번 버스 강남역→삼성역 (배차 10분, 평균 기다림 5분)")
    assert fake.params("/v1/api/subwayPathSchedule") == {"SID": "222", "EID": "219", "MODE": "1", "DAY": "3", "TIME": "1834", "apiKey": "od"}
    assert picked(result) == "택시" and not result.data["notify_late"] and not result.data["infeasible"]
    assert fake.params("/map-direction/v1/driving") == {"start": "127.0276,37.4979", "goal": "127.0631,37.5088", "option": "trafast"}
    assert fake.params("/v1/api/searchStation")["stationName"] == "삼성"
    driving = next(r for r in fake.requests if r.url.path == "/map-direction/v1/driving")
    assert driving.headers["x-ncp-apigw-api-key-id"] == "id" and driving.headers["x-ncp-apigw-api-key"] == "key"
    assert all("path" not in row for row in result.data["options"])  # lines go to the app, not to the model
    async with gangnam.acquire() as connection:
        saved = await store.latest_route(connection, "u_1", since=T0)
    lines = {row["label"]: row["path"] for row in saved["options"]}
    assert saved["recommended"] == result.data["recommended"] and saved["destination"]["lat"] == 37.5088
    assert lines["택시"] == [[37.4979, 127.0276], [37.5, 127.04], [37.5088, 127.0631]]
    assert lines["지하철"] == [[37.4979, 127.0276], [37.498, 127.0276], [37.5006, 127.0364], [37.5088, 127.0631], [37.5088, 127.0631]]


async def test_conditions_move_the_recommendation(gangnam):
    registry = registry_with(gangnam, FakeMaps())
    capped = await options(registry, max_cost_won=5000)
    assert picked(capped) == "지하철" and capped.data["notify_late"] and not capped.data["infeasible"]
    assert capped.data["options"][0]["excluded"] == ["비용 한도 5,000원 초과"]
    tolerant = await options(registry, max_cost_won=5000, max_late_min=10)
    assert picked(tolerant) == "지하철" and not tolerant.data["notify_late"]
    no_taxi = await options(registry, avoid=["taxi"], max_late_min=30, priority="time")
    assert picked(no_taxi) == "지하철" and no_taxi.data["conditions"]["avoid"] == ["taxi"]
    impossible = await options(registry, max_cost_won=0, on_time_required=True)
    assert impossible.data["infeasible"] and picked(impossible) == "택시"


async def test_named_origin_and_address(pool):
    fake = FakeMaps()
    result = await registry_with(pool, fake).dispatch(
        ctx(), "route_options", {"destination": "서울 송파구 올림픽로 300", "origin": "37.5045,127.0490"})
    assert not result.is_error, result.text
    assert result.data["destination"] == {
        "name": "서울특별시 송파구 올림픽로 300 롯데월드타워", "lat": 37.5126, "lng": 127.1025, "source": "naver_geocode"}
    assert fake.params("/map-geocode/v2/geocode") == {"query": "서울 송파구 올림픽로 300", "coordinate": "127.049,37.5045"}
    assert result.data["origin"]["source"] == "coordinates" and result.data["arrive_by"] is None
    assert fake.params("/map-direction/v1/driving")["start"] == "127.049,37.5045"
    assert picked(result) == "택시"  # no deadline: fastest


async def test_one_source_failing_keeps_the_others(gangnam):
    result = await options(registry_with(gangnam, FakeMaps(**{"/map-direction/v1/driving": (500, {})})))
    assert labels(result) == ["지하철", "버스"] and result.data["notify_late"]
    assert any(note.startswith("택시: MapsError") for note in result.data["notes"])
    maps.CACHE.clear()
    nothing = FakeMaps(**{"/map-direction/v1/driving": (500, {}),
                          "/v1/api/searchPubTransPathT": (200, {"error": [{"code": "-99", "message": "검색결과가 없습니다."}]})})
    failed = await options(registry_with(gangnam, nothing))
    assert failed.is_error and failed.text.startswith("maps_unavailable")


async def test_timetable_at_night_and_without_quota(gangnam):
    night = T0.replace(hour=1, minute=30)
    first_train = {"result": {"path": [{"info": {"departureTime": "05:31:00", "arrivalTime": "05:36:00"}}]}}
    result = await registry_with(gangnam, FakeMaps(**{"/v1/api/subwayPathSchedule": (200, first_train)}), now=night).dispatch(
        ctx(), "route_options", {"destination": "삼성역", "origin": "37.4979,127.0276"})
    excluded = {row["label"]: row["excluded"] for row in result.data["options"]}
    assert excluded["지하철"] == ["지금은 운행하지 않음 (첫차 05:31)"] and excluded["버스"] == ["지금은 운행하지 않음 (첫차 04:00)"]
    assert picked(result) == "택시"
    guessed = await options(registry_with(gangnam, FakeMaps(**{"/v1/api/subwayPathSchedule": (200, QUOTA)})))
    subway = next(row for row in guessed.data["options"] if row["label"] == "지하철")
    assert subway["minutes"] == 15 and "시간표를 못 받아" in subway["detail"]  # walk 4 + half headway 3 + ride 5 + walk 3
    maps.CACHE.clear()
    blocked = await options(registry_with(gangnam, FakeMaps(**{"/v1/api/searchPubTransPathT": (200, QUOTA)})))
    assert labels(blocked) == ["택시"] and any("하루 호출 한도" in note for note in blocked.data["notes"])


async def test_without_location_or_bad_arguments(aom_schema):  # noqa: F811
    registry = registry_with(aom_schema, FakeMaps())
    assert (await options(registry, user_id="u_9")).text.startswith("no_location")
    for bad in ({"avoid": ["plane"]}, {"arrive_by": "soon"}, {"max_cost_won": -1}, {"destination": " "}):
        result = await options(registry, **bad)
        assert result.is_error and result.text.startswith("bad_argument"), bad
