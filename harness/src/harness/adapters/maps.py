"""`route_options`: ways to reach a place from the user's last GPS location, ranked in code.

Transit comes from ODsay (`searchPubTransPathT`), taxi from NAVER Cloud Directions 5 (`trafast`:
real-time traffic and `taxiFare`), walking is a straight-line estimate up to WALK_MAX_M. Places
resolve through ODsay station search or NAVER geocoding; turning a shop or landmark name into an
address is the model's job. The model passes the user's conditions; the ranking is deterministic so that re-asking with
a changed condition moves the recommendation the same way every time.
"""

import asyncio
import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import asyncpg
import httpx

from harness.adapters import aom
from harness.adapters.mcp import ToolResult
from harness.config import Settings
from harness.domain import format_time
from harness.tools import ToolRegistry, ToolSpec, TurnContextLike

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
    params = {"stationName": name, "stationClass": "2", "displayCnt": "5", "startNO": "1", "apiKey": keys.odsay}
    if near:
        params["myLocation"] = f"{near.lng}:{near.lat}"
    stations = odsay_check(await get_json(client, "ODsay searchStation", f"{ODSAY}/searchStation", params)).get("station") or []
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
    lanes = leg.get("lane") or []
    lane = lanes[0] if isinstance(lanes, list) and lanes else lanes if isinstance(lanes, dict) else {}
    line = f"{lane['busNo']}번 버스" if lane.get("busNo") else lane.get("name") or ""
    return f"{line} {leg.get('startName', '')}→{leg.get('endName', '')}".strip()


async def transit_options(client: httpx.AsyncClient, keys: Keys, origin: Place, dest: Place) -> list[Option]:
    params = {"SX": origin.lng, "SY": origin.lat, "EX": dest.lng, "EY": dest.lat, "OPT": 0, "apiKey": keys.odsay}
    result = odsay_check(await get_json(client, "ODsay searchPubTransPathT", f"{ODSAY}/searchPubTransPathT", params))
    best: dict[tuple[str, ...], Option] = {}
    for path in result.get("path") or []:
        uses = PATH_USES.get(path.get("pathType"))
        if uses is None or uses in best:
            continue
        info = path["info"]
        legs = [leg_text(leg) for leg in path.get("subPath") or [] if leg.get("trafficType") in (1, 2)]
        rides = info.get("busTransitCount", 0) + info.get("subwayTransitCount", 0)
        detail = f"{' → '.join(legs)}, 환승 {max(rides - 1, 0)}번, 걷기 {info.get('totalWalk', 0)}m"
        best[uses] = Option(TRANSIT_LABEL[uses], uses, int(info["totalTime"]), int(info.get("payment", 0)), detail)
    return sorted(best.values(), key=lambda option: option.minutes)[:TRANSIT_KEEP]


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
    return [Option("택시", ("taxi",), drive_min + TAXI_PICKUP_MIN, int(summary.get("taxiFare", 0)), detail)]


def walk_options(origin: Place, dest: Place) -> list[Option]:
    meters = distance_m(origin, dest) * WALK_DETOUR
    if meters > WALK_MAX_M:
        return []
    minutes = max(1, math.ceil(meters / WALK_MPS / 60))
    return [Option("걷기", ("walk",), minutes, 0, f"약 {round(meters, -1):.0f}m (직선 거리로 어림)")]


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
        if avoided := [mode for mode in option.uses if mode in cond.avoid]:
            excluded.append("피하는 수단(" + ", ".join(avoided) + ")")
        if cond.on_time_required and not on_time:
            excluded.append("제시간에 못 닿음")
        rows.append({
            "id": f"o{number}", "label": option.label, "minutes": option.minutes, "arrive_at": format_time(arrive_at),
            "late_min": late, "on_time": on_time, "cost_won": option.cost_won, "detail": option.detail, "excluded": excluded,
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
        notes.append(f"{name}: 출발지와 도착지가 700m 안이라 대중교통 결과가 없다" if error.code == ODSAY_TOO_CLOSE else f"{name}: {error}")
    except (MapsError, httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as error:
        notes.append(f"{name}: {type(error).__name__}: {error}")
    return []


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
            calls = [attempt("대중교통", transit_options(client, keys, origin, dest), notes) if keys.odsay else None,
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
        return ToolResult(data={
            "now": format_time(now), "origin": {**origin.json(), **origin_info}, "destination": dest.json(),
            "arrive_by": format_time(arrive_by) if arrive_by else None, "conditions": cond.json(),
            **rank(options, now, arrive_by, cond), "notes": notes,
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
