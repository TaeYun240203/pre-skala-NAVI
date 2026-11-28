"""`route_options`: ways to reach a place from the user's last GPS location, ranked in code.

Transit comes from ODsay (`searchPubTransPathT`), taxi from NAVER Cloud Directions 5 (`trafast`:
real-time traffic and `taxiFare`), walking is a straight-line estimate up to WALK_MAX_M. Places
resolve through ODsay station search or NAVER geocoding; turning a shop or landmark name into an
address is the model's job. The model passes the user's conditions; the ranking is deterministic so that re-asking with
a changed condition moves the recommendation the same way every time.
"""

import asyncio
import dataclasses
import logging
import math
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import asyncpg
import httpx

from harness import store
from harness.adapters import aom
from harness.adapters.mcp import ToolResult
from harness.config import Settings
from harness.domain import format_time
from harness.tools import ToolRegistry, ToolSpec, TurnContextLike

log = logging.getLogger("harness.maps")
NCP = "https://maps.apigw.ntruss.com"
DRIVING_URL = f"{NCP}/map-direction/v1/driving"
GEOCODE_URL = f"{NCP}/map-geocode/v2/geocode"
ODSAY = "https://api.odsay.com/v1/api"
TIMEOUT_S = 5.0
TAXI_PICKUP_MIN = 3
WALK_MAX_M = 2000
WALK_MPS = 1.2
WALK_DETOUR = 1.3
STALE_LOCATION_S = 600
TRANSIT_KEEP = 2
ODSAY_TOO_CLOSE = "-98"
ODSAY_QUOTA = "429"
TRANSFER_MIN = 2
MAP_POINTS = 300
ROUTE_KEEP = timedelta(hours=6)
NOT_RUNNING_GAP = timedelta(minutes=60)
CACHE_TTL_S = {"station": 6 * 3600, "bus": 6 * 3600, "paths": 120, "subway": 60}
CACHE: dict[tuple, tuple[float, Any]] = {}
MODES = ("subway", "bus", "taxi", "walk")
PRIORITIES = ("cost", "time")
PATH_USES = {1: ("subway",), 2: ("bus",), 3: ("bus", "subway")}
TRANSIT_LABEL = {("subway",): "지하철", ("bus",): "버스", ("bus", "subway"): "버스+지하철"}
COORDS = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


class MapsError(RuntimeError):
    pass


class OdsayError(MapsError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"ODsay {code}: {message}")
        self.code = code


@dataclass(frozen=True, slots=True)
class Keys:
    ncp_id: str | None = None
    ncp_key: str | None = None
    odsay: str | None = None

    @classmethod
    def from_settings(cls, settings: Settings | None) -> "Keys":
        if settings is None:
            return cls()
        return cls(settings.ncp_maps_key_id, settings.ncp_maps_key, settings.odsay_api_key)

    @property
    def ncp(self) -> dict[str, str] | None:
        if self.ncp_id and self.ncp_key:
            return {"x-ncp-apigw-api-key-id": self.ncp_id, "x-ncp-apigw-api-key": self.ncp_key}
        return None


@dataclass(frozen=True, slots=True)
class Place:
    name: str
    lat: float
    lng: float
    source: str

    def json(self) -> dict:
        return {"name": self.name, "lat": round(self.lat, 6), "lng": round(self.lng, 6), "source": self.source}


@dataclass(frozen=True, slots=True)
class Option:
    label: str
    uses: tuple[str, ...]
    minutes: int
    cost_won: int
    detail: str
    unavailable: str | None = None
    path: tuple[tuple[float, float], ...] = ()  # (lat, lng) points for the app's map


@dataclass(frozen=True, slots=True)
class Conditions:
    max_cost_won: int | None = None
    max_late_min: int = 0
    on_time_required: bool = False
    avoid: tuple[str, ...] = ()
    priority: str = "cost"

    def json(self) -> dict:
        return {"max_cost_won": self.max_cost_won, "max_late_min": self.max_late_min,
                "on_time_required": self.on_time_required, "avoid": list(self.avoid), "priority": self.priority}


def distance_m(a: Place, b: Place) -> float:
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b.lng - a.lng) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


async def get_json(client: httpx.AsyncClient, name: str, url: str, params: dict, headers: dict | None = None) -> Any:
    response = await client.get(url, params=params, headers=headers)
    if response.status_code != 200:
        raise MapsError(f"{name} HTTP {response.status_code}: {response.text[:200]}")
    return response.json()


def odsay_check(data: Any) -> dict:
    error = data.get("error") if isinstance(data, dict) else "not a JSON object"
    if error is None:
        return data.get("result") or {}
    first = error[0] if isinstance(error, list) and error else error
    if isinstance(first, dict):
        raise OdsayError(str(first.get("code", "")), str(first.get("msg") or first.get("message") or ""))
    raise OdsayError("", str(first))


def parse_coords(text: str) -> Place | None:
    match = COORDS.match(text)
    if not match:
        return None
    lat, lng = float(match[1]), float(match[2])
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return Place(text.strip(), lat, lng, "coordinates")


async def station_search(client: httpx.AsyncClient, keys: Keys, query: str, near: Place | None) -> Place | None:
    name = query.strip().removesuffix("역").strip() or query.strip()
    params = {"stationName": name, "stationClass": "2", "apiKey": keys.odsay}
    if near:
        params["myLocation"] = f"{near.lng}:{near.lat}"
    found = await cached("station", (name, params.get("myLocation")), lambda: odsay(client, "searchStation", params))
    stations = found.get("station") or []
    if not stations:
        return None
    station = next((s for s in stations if s.get("stationName") == name), stations[0])
    lane = f"({station['laneName']})" if station.get("laneName") else ""
    return Place(f"{station['stationName']}역{lane}", float(station["y"]), float(station["x"]), "odsay_station")


async def geocode(client: httpx.AsyncClient, keys: Keys, query: str, near: Place | None) -> Place | None:
    params = {"query": query}
    if near:
        params["coordinate"] = f"{near.lng},{near.lat}"
    data = await get_json(client, "NAVER geocode", GEOCODE_URL, params, {**(keys.ncp or {}), "Accept": "application/json"})
    addresses = data.get("addresses") or []
    if not addresses:
        return None
    first = addresses[0]
    return Place(first.get("roadAddress") or first.get("jibunAddress") or query, float(first["y"]), float(first["x"]), "naver_geocode")


Finder = Callable[[httpx.AsyncClient, Keys, str, Place | None], Awaitable[Place | None]]


def finders(keys: Keys, query: str) -> list[Finder]:
    station_first = query.strip().endswith("역")
    found: list[Finder] = []
    if keys.odsay and station_first:
        found.append(station_search)
    if keys.ncp:
        found.append(geocode)
    if keys.odsay and not station_first:
        found.append(station_search)
    return found


async def resolve_place(client: httpx.AsyncClient, keys: Keys, query: str, near: Place | None, errors: list[str]) -> Place | None:
    if place := parse_coords(query):
        return place
    for finder in finders(keys, query):
        try:
            place = await finder(client, keys, query, near)
        except (MapsError, httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            errors.append(f"{finder.__name__}: {error}")
            continue
        if place:
            return place
    return None


def leg_text(leg: dict) -> str:
    return f"{line_name(leg)} {leg.get('startName', '')}→{leg.get('endName', '')}".strip()


def first_lane(leg: dict) -> dict:
    lanes = leg.get("lane") or []
    return lanes[0] if isinstance(lanes, list) and lanes else lanes if isinstance(lanes, dict) else {}


def line_name(leg: dict) -> str:
    lane = first_lane(leg)
    return f"{lane['busNo']}번 버스" if lane.get("busNo") else lane.get("name") or ""


async def cached(kind: str, key: tuple, load: Callable[[], Awaitable[Any]]) -> Any:
    """ODsay's daily quota is small: keep station, bus line and timetable answers for CACHE_TTL_S[kind]."""
    now = time.monotonic()
    hit = CACHE.get((kind, *key))
    if hit and hit[0] > now:
        return hit[1]
    value = await load()
    CACHE[(kind, *key)] = (now + CACHE_TTL_S[kind], value)
    return value


async def odsay(client: httpx.AsyncClient, api: str, params: dict) -> dict:
    return odsay_check(await get_json(client, f"ODsay {api}", f"{ODSAY}/{api}", params))


def day_code(t: datetime) -> int:
    """ODsay timetable day: 1 weekday, 2 Saturday, 3 Sunday (public holidays are not known here)."""
    return {5: 2, 6: 3}.get(t.weekday(), 1)


def at_or_after(base: datetime, clock_text: str) -> datetime:
    """`HH:MM[:SS]` (hours may pass 24) as the first such moment not before `base` (one minute of slack)."""
    parts = [int(part) for part in clock_text.split(":")]
    moment = base.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
        hours=parts[0], minutes=parts[1], seconds=parts[2] if len(parts) > 2 else 0)
    while moment < base - timedelta(minutes=1):
        moment += timedelta(days=1)
    return moment


def minutes_of_day(clock_text: str | None) -> int | None:
    if not clock_text or not re.fullmatch(r"\d{1,2}:\d{2}", clock_text.strip()):
        return None
    hours, minutes = clock_text.strip().split(":")
    return int(hours) * 60 + int(minutes)


async def subway_leg(client: httpx.AsyncClient, keys: Keys, leg: dict, t: datetime) -> tuple[datetime, str, str | None]:
    """The first scheduled train from the boarding station at or after `t` (ODsay subwayPathSchedule)."""
    params = {"SID": leg["startID"], "EID": leg["endID"], "MODE": 1, "DAY": day_code(t), "TIME": t.strftime("%H%M"), "apiKey": keys.odsay}
    result = await cached("subway", (params["SID"], params["EID"], params["DAY"], params["TIME"]),
                          lambda: odsay(client, "subwayPathSchedule", params))
    info = result["path"][0]["info"]
    depart = at_or_after(t, info["departureTime"])
    arrive = at_or_after(depart, info["arrivalTime"])
    text = f"{line_name(leg)} {leg.get('startName', '')} {depart:%H:%M} 출발 → {leg.get('endName', '')} {arrive:%H:%M} 도착"
    return arrive, text, f"지금은 운행하지 않음 (첫차 {depart:%H:%M})" if depart - t > NOT_RUNNING_GAP else None


def bus_interval(detail: dict, t: datetime, fallback: Any) -> int:
    by_day = {1: "bus_Interval_Week", 2: "bus_Interval_Sat", 3: "bus_Interval_Sun"}[day_code(t)]
    for value in (detail.get(by_day), detail.get("busInterval"), fallback):
        if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
            return int(value)
    return 0


def bus_not_running(detail: dict, t: datetime) -> str | None:
    first, last = minutes_of_day(detail.get("busFirstTime")), minutes_of_day(detail.get("busLastTime"))
    if first is None or last is None:
        return None
    now = t.hour * 60 + t.minute
    if last >= 1440:
        last -= 1440
    running = first <= now <= last if first <= last else now >= first or now <= last
    return None if running else f"지금은 운행하지 않음 (첫차 {detail['busFirstTime']})"


async def bus_leg(client: httpx.AsyncClient, keys: Keys, leg: dict, t: datetime) -> tuple[datetime, str, str | None]:
    """Service hours and the day's headway from ODsay busLaneDetail; the wait is half the headway (no live arrivals)."""
    bus_id = first_lane(leg).get("busID")
    detail: dict = {}
    if bus_id:
        try:
            detail = await cached("bus", (bus_id,), lambda: odsay(client, "busLaneDetail", {"busID": bus_id, "apiKey": keys.odsay}))
        except (MapsError, httpx.HTTPError, ValueError):
            detail = {}
    interval = bus_interval(detail, t, leg.get("intervalTime"))
    wait = math.ceil(interval / 2)
    arrive = t + timedelta(minutes=wait + int(leg.get("sectionTime", 0)))
    text = f"{leg_text(leg)} (배차 {interval}분, 평균 기다림 {wait}분)" if interval else leg_text(leg)
    return arrive, text, bus_not_running(detail, t)


async def timed_path(client: httpx.AsyncClient, keys: Keys, path: dict, now: datetime, notes: list[str]) -> Option:
    """Walk the path's legs from `now`: walks by their time, trains by the timetable, buses by headway."""
    uses = PATH_USES[path["pathType"]]
    t, legs, stopped, after_train = now, [], None, False
    for leg in path.get("subPath") or []:
        kind = leg.get("trafficType")
        if kind == 3:
            t += timedelta(minutes=int(leg.get("sectionTime", 0)))
            after_train = False
            continue
        if kind == 1:
            if after_train:
                t += timedelta(minutes=TRANSFER_MIN)
            try:
                t, text, problem = await subway_leg(client, keys, leg, t)
            except (MapsError, httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as error:
                wait = math.ceil(int(leg.get("intervalTime") or 0) / 2)
                t += timedelta(minutes=wait + int(leg.get("sectionTime", 0)))
                text, problem = f"{leg_text(leg)} (시간표를 못 받아 배차 간격으로 어림)", None
                notes.append(f"지하철 시간표: {error}")
            after_train = True
        elif kind == 2:
            t, text, problem = await bus_leg(client, keys, leg, t)
            after_train = False
        else:
            continue
        legs.append(text)
        stopped = stopped or problem
    info = path["info"]
    rides = info.get("busTransitCount", 0) + info.get("subwayTransitCount", 0)
    detail = f"{' → '.join(legs)}, 환승 {max(rides - 1, 0)}번, 걷기 {info.get('totalWalk', 0)}m"
    minutes = max(1, math.ceil((t - now).total_seconds() / 60))
    return Option(TRANSIT_LABEL[uses], uses, minutes, int(info.get("payment", 0)), detail, stopped, transit_path(path))


def transit_path(path: dict) -> tuple[tuple[float, float], ...]:
    """Stops of every ride in order; walks show as straight lines between them (ODsay gives no walk geometry here)."""
    points: list[tuple[float, float]] = []
    for leg in path.get("subPath") or []:
        stops = (leg.get("passStopList") or {}).get("stations") or []
        points += [(float(stop["y"]), float(stop["x"])) for stop in stops if "x" in stop and "y" in stop]
    return tuple(points)


async def transit_options(client: httpx.AsyncClient, keys: Keys, origin: Place, dest: Place, now: datetime, notes: list[str]) -> list[Option]:
    params = {"SX": origin.lng, "SY": origin.lat, "EX": dest.lng, "EY": dest.lat, "OPT": 0, "apiKey": keys.odsay}
    key = tuple(round(value, 4) for value in (origin.lat, origin.lng, dest.lat, dest.lng))
    result = await cached("paths", key, lambda: odsay(client, "searchPubTransPathT", params))
    firsts: dict[tuple[str, ...], dict] = {}
    for path in result.get("path") or []:
        uses = PATH_USES.get(path.get("pathType"))
        if uses is not None and uses not in firsts:
            firsts[uses] = path
    timed = await asyncio.gather(*(timed_path(client, keys, path, now, notes) for path in firsts.values()))
    ends = ((origin.lat, origin.lng),), ((dest.lat, dest.lng),)
    timed = [dataclasses.replace(option, path=ends[0] + option.path + ends[1]) for option in timed]
    return sorted(timed, key=lambda option: (option.unavailable is not None, option.minutes))[:TRANSIT_KEEP]


async def taxi_options(client: httpx.AsyncClient, keys: Keys, origin: Place, dest: Place) -> list[Option]:
    params = {"start": f"{origin.lng},{origin.lat}", "goal": f"{dest.lng},{dest.lat}", "option": "trafast"}
    data = await get_json(client, "NAVER driving", DRIVING_URL, params, keys.ncp)
    if data.get("code") != 0:
        raise MapsError(f"NAVER driving code {data.get('code')}: {data.get('message', '')}")
    route = data["route"]["trafast"][0]
    summary = route["summary"]
    drive_min = math.ceil(summary["duration"] / 60000)
    jammed = dict.fromkeys(s["name"] for s in route.get("section") or [] if s.get("congestion") == 3 and s.get("name"))
    detail = f"{summary['distance'] / 1000:.1f}km, 운전 {drive_min}분 + 잡는 시간 {TAXI_PICKUP_MIN}분(추정)"
    if jammed:
        detail += f", 막히는 길: {', '.join(jammed)}"
    points = route.get("path") or []
    sample = points[::max(1, len(points) // MAP_POINTS)]
    if points and sample[-1] != points[-1]:
        sample.append(points[-1])
    path = tuple((float(lat), float(lng)) for lng, lat in sample)
    return [Option("택시", ("taxi",), drive_min + TAXI_PICKUP_MIN, int(summary.get("taxiFare", 0)), detail, path=path)]


def walk_options(origin: Place, dest: Place) -> list[Option]:
    meters = distance_m(origin, dest) * WALK_DETOUR
    if meters > WALK_MAX_M:
        return []
    minutes = max(1, math.ceil(meters / WALK_MPS / 60))
    return [Option("걷기", ("walk",), minutes, 0, f"약 {round(meters, -1):.0f}m (직선 거리로 어림)",
                   path=((origin.lat, origin.lng), (dest.lat, dest.lng)))]


def rank(options: list[Option], now: datetime, arrive_by: datetime | None, cond: Conditions) -> dict:
    """Options by arrival with `late_min`/`excluded`, plus the pick: on-time and allowed first (cheapest, or
    fastest when priority is time), else the least late allowed one with notify_late, else the closest."""
    rows = []
    for number, option in enumerate(sorted(options, key=lambda o: (o.minutes, o.cost_won)), 1):
        arrive_at = now + timedelta(minutes=option.minutes)
        late = max(0, math.ceil((arrive_at - arrive_by).total_seconds() / 60)) if arrive_by else 0
        on_time = late <= cond.max_late_min
        excluded = []
        if cond.max_cost_won is not None and option.cost_won > cond.max_cost_won:
            excluded.append(f"비용 한도 {cond.max_cost_won:,}원 초과")
        if option.unavailable:
            excluded.append(option.unavailable)
        if avoided := [mode for mode in option.uses if mode in cond.avoid]:
            excluded.append("피하는 수단(" + ", ".join(avoided) + ")")
        if cond.on_time_required and not on_time:
            excluded.append("제시간에 못 닿음")
        rows.append({
            "id": f"o{number}", "label": option.label, "minutes": option.minutes, "arrive_at": format_time(arrive_at),
            "late_min": late, "on_time": on_time, "cost_won": option.cost_won, "detail": option.detail, "excluded": excluded,
            "path": [list(point) for point in option.path],
        })
    allowed = [row for row in rows if not row["excluded"]]
    timely = [row for row in allowed if row["on_time"]]
    notify_late = infeasible = False
    if timely:
        by_time = cond.priority == "time" or arrive_by is None
        order = ("minutes", "cost_won") if by_time else ("cost_won", "minutes")
        pick = min(timely, key=lambda row: (row[order[0]], row[order[1]]))
        reason = ("제시간에 닿는 안 가운데 " if arrive_by else "") + ("가장 빠르다" if by_time else "가장 싸다")
    elif allowed:
        pick = min(allowed, key=lambda row: (row["late_min"], row["cost_won"]))
        notify_late = True
        reason = "조건을 지키는 안이 모두 늦어서 가장 덜 늦는 안이다. 상대에게 늦는다고 알리기를 함께 권한다"
    else:
        pick = min(rows, key=lambda row: (len(row["excluded"]), row["late_min"], row["cost_won"]))
        notify_late, infeasible = not pick["on_time"], True
        reason = "모든 조건을 지키는 안이 없어서 조건을 가장 적게 어기는 안이다"
    return {"options": rows, "recommended": pick["id"], "reason": reason, "notify_late": notify_late, "infeasible": infeasible}


class BadArgument(ValueError):
    pass


def non_negative_int(args: dict, name: str) -> int | None:
    value = args.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise BadArgument(f"{name} must be a non-negative integer.")
    return value


def parse_args(args: dict) -> tuple[str, str | None, datetime | None, Conditions]:
    destination = args.get("destination")
    if not isinstance(destination, str) or not destination.strip():
        raise BadArgument("destination is required: a station, place name, address or 'lat,lng'.")
    origin = args.get("origin")
    if origin is not None and (not isinstance(origin, str) or not origin.strip()):
        raise BadArgument("origin must be a non-empty string when given.")
    try:
        arrive_by = aom.parse_time(args, "arrive_by") if args.get("arrive_by") is not None else None
    except aom.BadArgument as error:
        raise BadArgument(str(error)) from None
    avoid = args.get("avoid") or []
    if not isinstance(avoid, list) or any(mode not in MODES for mode in avoid):
        raise BadArgument(f"avoid must be a list of {', '.join(MODES)}.")
    priority = args.get("priority") or "cost"
    if priority not in PRIORITIES:
        raise BadArgument("priority must be cost or time.")
    on_time = args.get("on_time_required", False)
    if not isinstance(on_time, bool):
        raise BadArgument("on_time_required must be a boolean.")
    cond = Conditions(non_negative_int(args, "max_cost_won"), non_negative_int(args, "max_late_min") or 0,
                      on_time, tuple(dict.fromkeys(avoid)), priority)
    return destination.strip(), origin.strip() if origin else None, arrive_by, cond


async def gps_origin(pool: asyncpg.Pool, user_id: str, now: datetime) -> tuple[Place | None, dict | None, str | None]:
    try:
        row, _ = await aom.last_location(pool, user_id, now)
    except LookupError as error:
        return None, None, f"aom_unavailable: {error}"
    except aom.SHAPE_ERRORS as error:
        return None, None, f"aom_unavailable: {type(error).__name__}: {error}"
    if row is None:
        return None, None, "no_location: No GPS location recorded yet; ask the user where they are and pass origin."
    age = round((now - row["at"]).total_seconds())
    return Place("현재 위치(GPS)", row["lat"], row["lng"], "gps"), {"at": format_time(row["at"]), "age_seconds": age}, None


async def attempt(name: str, call: Awaitable[list[Option]], notes: list[str]) -> list[Option]:
    try:
        return await call
    except OdsayError as error:
        notes.append({ODSAY_TOO_CLOSE: f"{name}: 출발지와 도착지가 700m 안이라 대중교통 결과가 없다",
                      ODSAY_QUOTA: f"{name}: ODsay 하루 호출 한도를 넘어 오늘은 대중교통을 못 찾는다"}.get(error.code, f"{name}: {error}"))
    except (MapsError, httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as error:
        notes.append(f"{name}: {type(error).__name__}: {error}")
    return []


async def save_route(pool: asyncpg.Pool, user_id: str, now: datetime, origin: Place, dest: Place, ranked: dict) -> None:
    """Keep the latest comparison, with each option's line, for the app's map (`GET /harness/v1/route`)."""
    keep = ("id", "label", "arrive_at", "minutes", "cost_won", "excluded", "path")
    route = {"at": format_time(now), "origin": origin.json(), "destination": dest.json(), "recommended": ranked["recommended"],
             "options": [{key: row[key] for key in keep} for row in ranked["options"]]}
    try:
        async with pool.acquire() as connection:
            await store.save_route(connection, user_id, now, route)
    except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError) as error:
        log.warning("route not saved for %s: %s", user_id, type(error).__name__)


def make_route_options(pool: asyncpg.Pool, keys: Keys, clock: Callable[[], datetime],
                       transport: httpx.AsyncBaseTransport | None = None):
    async def route_options(ctx: TurnContextLike, args: dict, *, conn: Any = None) -> ToolResult:
        try:
            destination, origin_text, arrive_by, cond = parse_args(args)
        except BadArgument as error:
            return ToolResult(is_error=True, text=f"bad_argument: {error}")
        now = clock()
        notes: list[str] = []
        async with httpx.AsyncClient(timeout=TIMEOUT_S, transport=transport) as client:
            if origin_text:
                origin, origin_info = await resolve_place(client, keys, origin_text, None, notes), {}
                if origin is None:
                    return ToolResult(is_error=True, text=f"place_not_found: origin {origin_text!r}. {'; '.join(notes)}".strip())
            else:
                origin, origin_info, problem = await gps_origin(pool, ctx.user_id, now)
                if origin is None:
                    return ToolResult(is_error=True, text=problem or "no_location")
                if origin_info["age_seconds"] > STALE_LOCATION_S:
                    notes.append(f"위치가 {origin_info['age_seconds'] // 60}분 전 것이다")
            dest = await resolve_place(client, keys, destination, origin, notes)
            if dest is None:
                hint = "a street address, 'lat,lng'" + (" or a station name" if keys.odsay else "")
                return ToolResult(is_error=True, text=f"place_not_found: {destination!r}. Pass {hint}; look up a shop or landmark's address yourself, or ask the user. {'; '.join(notes)}".strip())
            calls = [attempt("대중교통", transit_options(client, keys, origin, dest, now, notes), notes) if keys.odsay else None,
                     attempt("택시", taxi_options(client, keys, origin, dest), notes) if keys.ncp else None]
            found = await asyncio.gather(*(call for call in calls if call is not None))
        options = [option for group in found for option in group] + walk_options(origin, dest)
        if not keys.odsay:
            notes.append("대중교통: ODSAY_API_KEY가 없다")
        if not keys.ncp:
            notes.append("택시: NCP_MAPS_KEY_ID·NCP_MAPS_KEY가 없다")
        if not options:
            return ToolResult(is_error=True, text="maps_unavailable: no route found. " + "; ".join(notes))
        if any("taxi" in option.uses for option in options):
            notes.append(f"택시 시간에는 잡는 시간 {TAXI_PICKUP_MIN}분(추정)이 들어 있다")
        ranked = rank(options, now, arrive_by, cond)
        if pool is not None:
            await save_route(pool, ctx.user_id, now, origin, dest, ranked)
        ranked["options"] = [{key: value for key, value in row.items() if key != "path"} for row in ranked["options"]]
        return ToolResult(data={
            "now": format_time(now), "origin": {**origin.json(), **origin_info}, "destination": dest.json(),
            "arrive_by": format_time(arrive_by) if arrive_by else None, "conditions": cond.json(),
            **ranked, "notes": notes,
        })
    return route_options


ROUTE_OPTIONS_SCHEMA = {
    "type": "object",
    "properties": {
        "destination": {"type": "string", "description": "Where the user is going: a street address or 'lat,lng'. A station name (e.g. 삼성역) resolves only when transit (ODsay) is configured; otherwise pass the station's address or coordinates. For a shop or landmark, find its address yourself first (calendar event location, memory, what you know)."},
        "arrive_by": {"type": "string", "description": f"Optional. When the user must arrive. {aom.TIME_HELP}"},
        "origin": {"type": "string", "description": "Optional. Start place (station, street address or 'lat,lng') when the user names one; default is the user's last GPS location."},
        "max_cost_won": {"type": "integer", "minimum": 0, "description": "Optional. Most the user will pay, in won."},
        "max_late_min": {"type": "integer", "minimum": 0, "description": "Optional. Minutes late the user accepts; default 0."},
        "on_time_required": {"type": "boolean", "description": "Optional. True when the user must not be late at all."},
        "avoid": {"type": "array", "items": {"type": "string", "enum": list(MODES)}, "description": "Optional. Modes the user will not use."},
        "priority": {"type": "string", "enum": list(PRIORITIES), "description": "Optional. cost (default): cheapest on-time option; time: fastest."},
    },
    "required": ["destination"],
    "additionalProperties": False,
}


def register(registry: ToolRegistry, *, pool: asyncpg.Pool, settings: Settings | None, clock: Callable[[], datetime]) -> None:
    """Add `route_options` when NAVER Cloud Maps or ODsay keys are set; nothing otherwise."""
    keys = Keys.from_settings(settings)
    if not (keys.ncp or keys.odsay):
        return
    registry.add(ToolSpec(
        "route_options",
        "Compare ways to get from the user's last GPS location (or origin) to a place: transit (ODsay), taxi with"
        " real-time traffic and fare (NAVER), walking when close. Pass arrive_by and every travel condition the user"
        " stated; options are ranked in code and the result gives recommended, reason, notify_late and infeasible."
        " Call it again whenever a condition or the location changes. Quote only its times and fares.",
        ROUTE_OPTIONS_SCHEMA, make_route_options(pool, keys, clock),
    ))
